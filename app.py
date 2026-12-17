"""Collects dependencies from requirements.txt files and downloads their archives for offline installation."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

__version__ = "0.3.0"

DEFAULT_INDEX_URL = "https://pypi.org/simple/"
FALLBACK_INDEX_URLS = (
    "https://pypi.python.org/simple/",
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.tuna.tsinghua.edu.cn/simple/",
)
PIP_NETWORK_TIMEOUT = "15"
PIP_RETRIES = "1"
DOWNLOAD_TIMEOUT = 300
SHUTDOWN_POLL_INTERVAL = 0.5
SOURCE_FAILURE_THRESHOLD = 2
ANY_VERSION = "any"
GLOBAL_REPORT_NAME = "global_download_report.json"
ALL_REQUIREMENTS_NAME = "all_requirements.txt"
STORAGE_DIR_NAME = "smart-pip-collector"
PACKAGES_DIR_NAME = "packages"
RUNS_DIR_NAME = "runs"
CACHE_INDEX_NAME = "cache_index.json"
HISTORY_FILE_NAME = "history.jsonl"
CACHE_INDEX_VERSION = 1
CACHE_SOURCE_NAME = "cache"
STAGING_PREFIX = "staging-"
ARCHIVE_SUFFIXES = ('.whl', '.zip', '.tar.gz', '.tgz', '.tar.bz2', '.tar.xz', '.egg')
RUN_LOG_NAME = "run.log"
RUN_REPORT_NAME = "report.txt"
RUN_DOWNLOADED_NAME = "downloaded.txt"
RUN_PROBLEMS_NAME = "problems.txt"
ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')

REQUIREMENT_RE = re.compile(
    r'^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)'
    r'\s*(?:\[(?P<extras>[^\]]*)\])?'
    r'\s*(?P<spec>.*)$'
)
SPECIFIER_RE = re.compile(r'^(==|!=|~=|>=|<=|>|<)\s*([A-Za-z0-9._*+!-]+)$')
INLINE_COMMENT_RE = re.compile(r'\s+#.*$')
RATE_LIMIT_MARKERS = ('429', 'too many requests', 'rate limit')
PIP_NOISE_PREFIXES = ('WARNING: Retrying', 'WARNING: Connection')
PARSE_OK = 'ok'
PARSE_SKIP = 'skip'
PARSE_INVALID = 'invalid'
ERROR_SUMMARY_LIMIT = 200
CONNECTIVITY_MARKERS = (
    'connection refused',
    'connection aborted',
    'connection reset',
    'could not connect',
    'failed to establish a new connection',
    'max retries exceeded',
    'name resolution',
    'network is unreachable',
    'no route to host',
    'proxy error',
    'read timed out',
    'timeout',
    'tunnel connection failed',
)


class Colors:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'


class GracefulExiter:
    def __init__(self):
        self.shutdown = False
        self.executor = None
        self.futures = []
        self.processes: Set[subprocess.Popen] = set()
        self.lock = threading.Lock()
        signal.signal(signal.SIGINT, self.exit_gracefully)
        signal.signal(signal.SIGTERM, self.exit_gracefully)

    def exit_gracefully(self, signum, frame):
        if self.shutdown:
            print_colored("\nForce exit", Colors.FAIL)
            sys.exit(1)

        print_colored("\nShutdown requested, stopping downloads", Colors.WARNING)
        self.shutdown = True

        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)

        for future in self.futures:
            future.cancel()

        self.terminate_processes()

    def is_shutdown_requested(self) -> bool:
        return self.shutdown

    def set_executor(self, executor):
        self.executor = executor

    def add_future(self, future):
        self.futures.append(future)

    def register_process(self, process: subprocess.Popen) -> None:
        with self.lock:
            self.processes.add(process)

    def unregister_process(self, process: subprocess.Popen) -> None:
        with self.lock:
            self.processes.discard(process)

    def terminate_processes(self) -> None:
        with self.lock:
            running = list(self.processes)
        for process in running:
            if process.poll() is not None:
                continue
            try:
                process.terminate()
            except OSError:
                pass


def print_colored(message: str, color: str = '', end: str = '\n'):
    timestamp = datetime.now().strftime('%H:%M:%S')
    print(f"{color}[{timestamp}] {message}{Colors.ENDC}", end=end, flush=True)


def print_success(message: str):
    print_colored(f"OK {message}", Colors.GREEN)


def print_info(message: str):
    print_colored(f"i {message}", Colors.CYAN)


def print_warning(message: str):
    print_colored(f"! {message}", Colors.WARNING)


def print_error(message: str):
    print_colored(f"x {message}", Colors.FAIL)


def print_header(message: str):
    print_colored(f"{'=' * 60}", Colors.BLUE)
    print_colored(f"{message}", Colors.BOLD + Colors.BLUE)
    print_colored(f"{'=' * 60}", Colors.BLUE)


class RunLogger:
    def __init__(self, path: Path):
        self.path = path
        self.stream = open(path, 'w', encoding='utf-8')
        self.lock = threading.Lock()
        self.original_stdout = sys.stdout
        self.original_stderr = sys.stderr
        self.attached = False

    def attach(self) -> None:
        sys.stdout = self
        sys.stderr = self
        self.attached = True

    def detach(self) -> None:
        if not self.attached:
            return
        sys.stdout = self.original_stdout
        sys.stderr = self.original_stderr
        self.attached = False
        try:
            self.stream.close()
        except OSError:
            pass

    def write(self, data: str) -> int:
        with self.lock:
            try:
                self.stream.write(ANSI_RE.sub('', data))
                self.stream.flush()
            except (OSError, ValueError):
                pass
            try:
                self.original_stdout.write(data)
                self.original_stdout.flush()
            except (OSError, ValueError):
                pass
        return len(data)

    def flush(self) -> None:
        with self.lock:
            for stream in (self.stream, self.original_stdout):
                try:
                    stream.flush()
                except (OSError, ValueError):
                    pass

    def isatty(self) -> bool:
        return False


def run_label_for(directory: str) -> str:
    name = Path(directory).expanduser().absolute().name or 'root'
    label = re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('._-')
    return label or 'root'


def create_run_dir(storage_root: Path, label: str) -> Path:
    runs_root = storage_root / RUNS_DIR_NAME
    runs_root.mkdir(parents=True, exist_ok=True)

    base_name = f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}_{label}"
    candidate = runs_root / base_name
    suffix = 1
    while candidate.exists():
        candidate = runs_root / f"{base_name}_{suffix}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def format_duration(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def summarize_metadata(all_metadata: Sequence[Dict]) -> Tuple[List[Tuple[str, str, Tuple[str, ...]]], List[Dict]]:
    downloaded: List[Tuple[str, str, Tuple[str, ...]]] = []
    problems: List[Dict] = []

    for metadata in all_metadata:
        name = str(metadata.get('package', ''))
        version = str(metadata.get('version', ''))
        extras = tuple(metadata.get('extras') or ())
        label = 'latest' if version == ANY_VERSION else version

        if metadata.get('success'):
            downloaded.append((name, version, extras))
        elif metadata.get('cancelled'):
            problems.append({'status': 'cancelled', 'package': name, 'version': label, 'error': 'interrupted by user'})
        elif metadata.get('rate_limited'):
            problems.append({'status': 'rate limited', 'package': name, 'version': label, 'error': str(metadata.get('error') or '')})
        else:
            problems.append({'status': 'failed', 'package': name, 'version': label, 'error': str(metadata.get('error') or '')})

    return downloaded, problems


def count_sources(all_metadata: Sequence[Dict]) -> Dict[str, int]:
    usage: Dict[str, int] = {}
    for metadata in all_metadata:
        source = metadata.get('source')
        if not source or not metadata.get('success') or source == CACHE_SOURCE_NAME:
            continue
        usage[str(source)] = usage.get(str(source), 0) + 1
    return dict(sorted(usage.items(), key=lambda item: (-item[1], item[0])))


def write_lines(path: Path, lines: Sequence[str]) -> None:
    try:
        with open(path, 'w', encoding='utf-8') as handle:
            for line in lines:
                handle.write(f"{line}\n")
    except OSError as exc:
        print_warning(f"Failed to write {path}: {exc}")


def write_run_artifacts(run_dir: Path, summary: Dict) -> None:
    downloaded_lines = sorted(
        {
            format_requirement_line(name, set(extras), version)
            for name, version, extras in summary.get('downloaded', [])
        },
        key=str.lower,
    )

    problem_entries = sorted(
        summary.get('problems', []),
        key=lambda item: (str(item.get('package', '')).lower(), str(item.get('version', ''))),
    )
    problem_lines = []
    for item in problem_entries:
        detail = f" - {item['error']}" if item.get('error') else ''
        problem_lines.append(f"{item['status']}: {item['package']} ({item['version']}){detail}")

    report_lines = [
        'Smart Pip Collector run report',
        '=' * 60,
        f"Storage root: {summary.get('storage_root', '')}",
        f"Run directory: {run_dir}",
        f"Run label: {summary.get('run_label', '')}",
        f"Started: {summary.get('started', '')}",
        f"Finished: {summary.get('finished', '')}",
        f"Elapsed time: {summary.get('elapsed', '')}",
        f"Search directory: {summary.get('search_directory', '')}",
        f"requirements.txt files: {summary.get('requirements_files', 0)}",
        f"Unique packages: {summary.get('unique_packages', 0)}",
        f"Version variants: {summary.get('variants', 0)}",
        f"Download tasks: {summary.get('tasks', 0)}",
        f"Reused from cache: {summary.get('reused', 0)}",
        f"Downloaded in this run: {summary.get('downloaded_this_run', 0)}",
        f"Interrupted by user: {'yes' if summary.get('interrupted') else 'no'}",
        '',
        'Download sources:',
    ]
    for position, description in enumerate(summary.get('sources', []), 1):
        report_lines.append(f"  {position}. {description}")

    usage = summary.get('source_usage') or {}
    if usage:
        report_lines.append('')
        report_lines.append('Successful downloads per source:')
        for name, count in usage.items():
            report_lines.append(f"  {name}: {count}")

    resolved = summary.get('resolved_unpinned') or {}
    if resolved:
        report_lines.append('')
        report_lines.append('Unpinned requirements resolved by this run:')
        for name, version in sorted(resolved.items()):
            report_lines.append(f"  {name}: {version}")

    report_lines.append('')
    report_lines.append(f'DOWNLOADED WITHOUT ERRORS ({len(downloaded_lines)})')
    report_lines.append('-' * 60)
    report_lines.extend(downloaded_lines or ['none'])
    report_lines.append('')
    report_lines.append(f'PROBLEMS ({len(problem_lines)})')
    report_lines.append('-' * 60)
    report_lines.extend(problem_lines or ['none'])

    write_lines(run_dir / RUN_REPORT_NAME, report_lines)
    write_lines(run_dir / RUN_DOWNLOADED_NAME, downloaded_lines)
    write_lines(run_dir / RUN_PROBLEMS_NAME, problem_lines)

    print_info(f"Run artifacts: {run_dir}")
    print_info(f"  {RUN_REPORT_NAME}: full summary, downloaded list first, problems below")
    print_info(f"  {RUN_DOWNLOADED_NAME}: {len(downloaded_lines)} requirements without errors")
    print_info(f"  {RUN_PROBLEMS_NAME}: {len(problem_lines)} entries with problems")
    print_info(f"  {RUN_LOG_NAME}: console log of this run")


class DownloadTracker:
    def __init__(self):
        self.total = 0
        self.completed = 0
        self.failed = 0
        self.cancelled = 0
        self.lock = threading.Lock()

    def update(self, success: bool, cancelled: bool = False):
        with self.lock:
            self.completed += 1
            if cancelled:
                self.cancelled += 1
            elif not success:
                self.failed += 1

    def get_progress_string(self) -> str:
        return f"[{self.completed}/{self.total}/{self.failed}]"


@dataclass
class Dependency:
    name: str
    versions: Set[str] = field(default_factory=set)
    extras: Set[str] = field(default_factory=set)
    projects: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ParsedRequirement:
    name: str
    version: Optional[str] = None
    extras: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DownloadRequest:
    name: str
    version: str
    extras: Tuple[str, ...]
    destination: Path

    @property
    def label(self) -> str:
        return "latest" if self.version == ANY_VERSION else self.version

    @property
    def specifier(self) -> str:
        base = self.name
        if self.extras:
            base = f"{self.name}[{','.join(self.extras)}]"
        if self.version == ANY_VERSION:
            return base
        return f"{base}=={self.version}"


@dataclass
class AdapterResult:
    adapter: str
    success: bool
    files: List[str] = field(default_factory=list)
    error: Optional[str] = None
    raw_error: str = ''
    rate_limited: bool = False
    duration: float = 0.0


class IndexAdapter(ABC):
    kind = "index"

    def __init__(self, name: str, location: str):
        self.name = name
        self.location = location

    @abstractmethod
    def build_command(self, request: DownloadRequest) -> List[str]:
        raise NotImplementedError

    def describe(self) -> str:
        return f"{self.name} ({self.location})"

    def fetch(self, request: DownloadRequest, timeout: int = DOWNLOAD_TIMEOUT,
              exiter: Optional['GracefulExiter'] = None) -> AdapterResult:
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                self.build_command(request),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            return AdapterResult(
                adapter=self.name,
                success=False,
                error=str(exc)[:ERROR_SUMMARY_LIMIT],
                raw_error=str(exc),
                duration=time.monotonic() - started,
            )

        if exiter is not None:
            exiter.register_process(process)

        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                stdout, stderr = '', ''
        finally:
            if exiter is not None:
                exiter.unregister_process(process)

        duration = time.monotonic() - started
        try:
            files = sorted(path.name for path in request.destination.iterdir() if path.is_file())
        except OSError:
            files = []

        if timed_out:
            return AdapterResult(
                adapter=self.name,
                success=False,
                files=files,
                error=f"timeout after {timeout}s",
                raw_error=f"TimeoutExpired after {timeout}s",
                duration=duration,
            )

        if process.returncode == 0:
            return AdapterResult(adapter=self.name, success=True, files=files, duration=duration)

        message = (stderr or '').strip() or (stdout or '').strip() or f"pip exited with code {process.returncode}"
        return AdapterResult(
            adapter=self.name,
            success=False,
            files=files,
            error=summarize_error(message),
            raw_error=message,
            rate_limited=is_rate_limited(message),
            duration=duration,
        )


class PipIndexAdapter(IndexAdapter):
    kind = "index"

    def build_command(self, request: DownloadRequest) -> List[str]:
        return [
            sys.executable, '-m', 'pip', 'download',
            '--index-url', self.location,
            '--no-deps',
            '--disable-pip-version-check',
            '--timeout', PIP_NETWORK_TIMEOUT,
            '--retries', PIP_RETRIES,
            '--dest', str(request.destination),
            request.specifier,
        ]


class PipFindLinksAdapter(IndexAdapter):
    kind = "local"

    def build_command(self, request: DownloadRequest) -> List[str]:
        return [
            sys.executable, '-m', 'pip', 'download',
            '--no-index',
            '--find-links', self.location,
            '--no-deps',
            '--disable-pip-version-check',
            '--dest', str(request.destination),
            request.specifier,
        ]


class AdapterChain:
    def __init__(self, adapters: Sequence[IndexAdapter], failure_threshold: int = SOURCE_FAILURE_THRESHOLD):
        self.adapters: List[IndexAdapter] = list(adapters)
        self.failure_threshold = failure_threshold
        self.lock = threading.Lock()
        self.consecutive_failures: Dict[str, int] = {}
        self.disabled: Set[str] = set()
        self.preferred: Optional[str] = None

    def __bool__(self) -> bool:
        return bool(self.adapters)

    def names(self) -> List[str]:
        return [adapter.name for adapter in self.adapters]

    def describe(self) -> List[str]:
        return [adapter.describe() for adapter in self.adapters]

    def active_adapters(self) -> List[IndexAdapter]:
        with self.lock:
            active = [adapter for adapter in self.adapters if adapter.name not in self.disabled]
            preferred = self.preferred

        if not active:
            return list(self.adapters)

        if preferred is None:
            return active

        ordered = [adapter for adapter in active if adapter.name == preferred]
        ordered.extend(adapter for adapter in active if adapter.name != preferred)
        return ordered

    def register(self, result: AdapterResult) -> None:
        if result.success:
            with self.lock:
                self.consecutive_failures.pop(result.adapter, None)
                self.preferred = result.adapter
            return

        if not is_connectivity_error(result.raw_error or result.error or ''):
            return

        disabled_now = False
        with self.lock:
            count = self.consecutive_failures.get(result.adapter, 0) + 1
            self.consecutive_failures[result.adapter] = count
            if count >= self.failure_threshold and result.adapter not in self.disabled:
                self.disabled.add(result.adapter)
                disabled_now = True

        if disabled_now:
            print_warning(
                f"Source {result.adapter} disabled for this run after {count} network failures, "
                f"remaining sources are used"
            )

    def fetch(self, request: DownloadRequest, timeout: int = DOWNLOAD_TIMEOUT,
              exiter: Optional['GracefulExiter'] = None) -> Tuple[AdapterResult, List[AdapterResult]]:
        attempts: List[AdapterResult] = []
        for adapter in self.active_adapters():
            if exiter is not None and exiter.is_shutdown_requested():
                break
            result = adapter.fetch(request, timeout, exiter)
            self.register(result)
            attempts.append(result)
            if result.success:
                return result, attempts
        if not attempts:
            return AdapterResult(adapter='none', success=False, error='no download sources configured'), attempts
        return attempts[-1], attempts


def is_rate_limited(error_message: str) -> bool:
    error_lower = error_message.lower()
    return any(marker in error_lower for marker in RATE_LIMIT_MARKERS)


def is_connectivity_error(error_message: str) -> bool:
    error_lower = error_message.lower()
    return any(marker in error_lower for marker in CONNECTIVITY_MARKERS)


def summarize_error(message: str, limit: int = ERROR_SUMMARY_LIMIT) -> str:
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    meaningful = [line for line in lines if not line.startswith(PIP_NOISE_PREFIXES)]
    errors = [line for line in meaningful if line.startswith('ERROR:')]
    candidate = errors[-1] if errors else (meaningful[-1] if meaningful else '')
    if not candidate:
        candidate = lines[-1] if lines else 'unknown error'
    return candidate[:limit]


def normalize_index_url(url: str) -> str:
    stripped = url.strip()
    if not stripped.endswith('/'):
        stripped = f"{stripped}/"
    return stripped


def adapter_name_for(url: str) -> str:
    netloc = urlparse(url).netloc
    return netloc or url


def configured_index_url() -> Optional[str]:
    env_value = os.environ.get('PIP_INDEX_URL', '').strip()
    if env_value:
        return env_value

    try:
        completed = subprocess.run(
            [sys.executable, '-m', 'pip', 'config', 'list'],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if completed.returncode != 0:
        return None

    for line in completed.stdout.splitlines():
        key, _, value = line.partition('=')
        if not key.strip().endswith('index-url'):
            continue
        candidate = value.strip().strip('"\'')
        if candidate:
            return candidate
    return None


def build_chain(args) -> AdapterChain:
    adapters: List[IndexAdapter] = []

    for raw_path in args.find_links or []:
        local_dir = Path(raw_path).expanduser().absolute()
        adapters.append(PipFindLinksAdapter(f'find-links:{local_dir.name}', str(local_dir)))

    if args.offline:
        if not adapters:
            print_error("Offline mode requires --find-links DIR")
            sys.exit(1)
        if args.index_url or args.mirror:
            print_error("Offline mode rejects --index-url and --mirror")
            sys.exit(1)
    elif args.index_url:
        url = normalize_index_url(args.index_url)
        adapters.append(PipIndexAdapter(adapter_name_for(url), url))
    else:
        configured = configured_index_url()
        if configured:
            url = normalize_index_url(configured)
            adapters.append(PipIndexAdapter(f"pip-config:{adapter_name_for(url)}", url))
        adapters.append(PipIndexAdapter(adapter_name_for(DEFAULT_INDEX_URL), DEFAULT_INDEX_URL))
        if not args.no_fallback:
            for url in FALLBACK_INDEX_URLS:
                adapters.append(PipIndexAdapter(adapter_name_for(url), url))

    for raw_url in args.mirror or []:
        url = normalize_index_url(raw_url)
        adapters.append(PipIndexAdapter(adapter_name_for(url), url))

    unique: List[IndexAdapter] = []
    seen: Set[Tuple[str, str]] = set()
    for adapter in adapters:
        key = (adapter.kind, adapter.location)
        if key in seen:
            continue
        seen.add(key)
        unique.append(adapter)

    return AdapterChain(unique)


def parse_requirement(line: str) -> Tuple[str, Optional[ParsedRequirement]]:
    stripped = INLINE_COMMENT_RE.sub('', line.strip()).strip()
    if not stripped or stripped.startswith('#'):
        return PARSE_SKIP, None
    if stripped.startswith('git+') or stripped.startswith('http') or stripped.startswith('-e'):
        print_warning(f"Skipping a non-standard dependency: {stripped}")
        return PARSE_SKIP, None
    if stripped.startswith('-'):
        print_warning(f"Skipping option line: {stripped}")
        return PARSE_SKIP, None

    spec_part, _, marker = stripped.partition(';')
    if marker.strip():
        print_warning(f"Environment marker ignored: {';' + marker}")

    match = REQUIREMENT_RE.match(spec_part.strip())
    if not match:
        return PARSE_INVALID, None

    name = match.group('name')
    extras_raw = match.group('extras') or ''
    extras = tuple(sorted({extra.strip() for extra in extras_raw.split(',') if extra.strip()}))
    spec = match.group('spec').strip()

    if spec.startswith('@'):
        print_warning(f"Skipping a direct URL dependency: {stripped}")
        return PARSE_SKIP, None

    version = None
    if spec:
        spec_match = SPECIFIER_RE.match(spec.split(',')[0].strip())
        if spec_match is None:
            return PARSE_INVALID, None
        version = spec_match.group(2).strip() or None

    return PARSE_OK, ParsedRequirement(name=name, version=version, extras=extras)


def find_requirements_files(directory: str) -> List[str]:
    requirements_files = []
    directory_path = Path(directory)

    print_info(f"Searching for requirements.txt files in {directory}")

    for path in sorted(directory_path.rglob('requirements.txt')):
        if any(part in {'.git', '.venv', 'venv', 'node_modules', '__pycache__'} for part in path.parts):
            continue
        requirements_files.append(str(path))
        print_colored(f"  Found: {path}", Colors.CYAN)

    return requirements_files


def get_project_name_from_path(file_path: str) -> str:
    return Path(file_path).parent.name


def collect_dependencies(requirements_files: List[str]) -> Dict[str, Dependency]:
    dependencies: Dict[str, Dependency] = {}

    for file_path in requirements_files:
        project_name = get_project_name_from_path(file_path)
        print_info(f"Processing {file_path}")

        try:
            with open(file_path, 'r', encoding='utf-8') as handle:
                for line_num, line in enumerate(handle, 1):
                    status, parsed = parse_requirement(line)

                    if status == PARSE_SKIP or parsed is None:
                        if status == PARSE_INVALID:
                            print_warning(f"    Line {line_num}: '{line.strip()}' not recognized")
                        continue

                    key = parsed.name.lower()
                    dependency = dependencies.get(key)
                    if dependency is None:
                        dependency = Dependency(name=parsed.name)
                        dependencies[key] = dependency

                    if parsed.version:
                        dependency.versions.add(parsed.version)
                        print_colored(f"    Added {parsed.name}=={parsed.version}", Colors.GREEN)
                    else:
                        dependency.versions.add(ANY_VERSION)
                        print_colored(f"    Added {parsed.name} (no version)", Colors.WARNING)

                    dependency.extras.update(parsed.extras)

                    if project_name not in dependency.projects:
                        dependency.projects.append(project_name)

        except OSError as exc:
            print_error(f"Error while reading {file_path}: {exc}")

    return dependencies


def get_optimal_workers() -> int:
    cpu_count = os.cpu_count() or 4
    workers = cpu_count * 2
    print_info(f"Using {workers} threads (CPU: {cpu_count})")
    return workers


def write_report(path: Path, payload: Dict) -> None:
    try:
        with open(path, 'w') as handle:
            json.dump(payload, handle, indent=2)
    except OSError as exc:
        print_warning(f"Failed to write report {path}: {exc}")


def normalize_package_name(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name.strip().lower())


def parse_archive_filename(filename: str) -> Optional[Tuple[str, str]]:
    lower = filename.lower()
    if lower.endswith('.whl'):
        parts = filename.split('-')
        if len(parts) < 5:
            return None
        return normalize_package_name(parts[0]), parts[1]

    if lower.endswith('.egg'):
        return None

    for suffix in ('.tar.gz', '.tar.bz2', '.tar.xz', '.tgz', '.zip'):
        if not lower.endswith(suffix):
            continue
        stem = filename[: -len(suffix)]
        if '-' not in stem:
            return None
        distribution, _, version = stem.rpartition('-')
        if not distribution or not version:
            return None
        return normalize_package_name(distribution), version

    return None


def version_key(version: str) -> Tuple:
    key = []
    for token in re.findall(r'\d+|[A-Za-z]+', version):
        if token.isdigit():
            key.append((0, int(token), ''))
        else:
            key.append((1, 0, token.lower()))
    return tuple(key)


def select_archive(paths: Sequence[Path]) -> Optional[Tuple[Path, str]]:
    best: Optional[Tuple[Path, str]] = None
    best_key: Optional[Tuple] = None

    for path in paths:
        parsed = parse_archive_filename(path.name)
        if parsed is None:
            continue
        parsed_version = parsed[1]
        candidate_key = (version_key(parsed_version), path.name.lower().endswith('.whl'))
        if best_key is None or candidate_key > best_key:
            best_key = candidate_key
            best = (path, parsed_version)

    return best


def sha256_of(path: Path) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def archive_is_intact(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
    except OSError:
        return False

    lower = path.name.lower()
    if lower.endswith(('.whl', '.zip', '.egg')):
        if not zipfile.is_zipfile(path):
            return False
        try:
            with zipfile.ZipFile(path) as archive:
                return bool(archive.namelist())
        except (zipfile.BadZipFile, OSError):
            return False

    if lower.endswith(('.tar.gz', '.tgz', '.tar.bz2', '.tar.xz')):
        try:
            with tarfile.open(path) as archive:
                archive.next()
            return True
        except (tarfile.TarError, OSError):
            return False

    return True


class ArchiveCache:
    def __init__(self, root: Path, verify: bool = True):
        self.root = root
        self.verify = verify
        self.index_path = root / CACHE_INDEX_NAME
        self.lock = threading.Lock()
        self.entries: Dict[str, Dict] = self.load_index()
        root.mkdir(parents=True, exist_ok=True)

    def load_index(self) -> Dict[str, Dict]:
        try:
            with open(self.index_path, 'r') as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return {}
        files = payload.get('files')
        return files if isinstance(files, dict) else {}

    def save_index(self) -> None:
        payload = {'version': CACHE_INDEX_VERSION, 'files': self.entries}
        try:
            temporary = self.index_path.with_suffix('.tmp')
            with open(temporary, 'w') as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
            temporary.replace(self.index_path)
        except OSError as exc:
            print_warning(f"Failed to update the cache index: {exc}")

    def register(self, path: Path, package: str, version: str, source: str) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            return
        digest = sha256_of(path)
        with self.lock:
            self.entries[path.name] = {
                'package': normalize_package_name(package),
                'version': version,
                'size': size,
                'sha256': digest,
                'source': source,
                'added': datetime.now().isoformat(timespec='seconds'),
            }
        self.save_index()

    def drop(self, filename: str) -> None:
        with self.lock:
            removed = self.entries.pop(filename, None)
        if removed is not None:
            self.save_index()

    def invalidate(self, path: Path) -> None:
        print_warning(f"Cached archive is damaged, removing: {path.name}")
        try:
            path.unlink()
        except OSError:
            pass
        self.drop(path.name)

    def is_usable(self, path: Path) -> bool:
        try:
            size = path.stat().st_size
        except OSError:
            return False
        if size == 0:
            return False

        entry = self.entries.get(path.name) or {}
        recorded_size = entry.get('size')
        if recorded_size is not None and recorded_size != size:
            return False

        if not archive_is_intact(path):
            return False

        if not self.verify:
            return True

        recorded_digest = entry.get('sha256')
        if not recorded_digest:
            return True

        actual = sha256_of(path)
        return actual is not None and actual == recorded_digest

    def archives(self) -> List[Path]:
        try:
            return sorted(
                path for path in self.root.iterdir()
                if path.is_file() and path.name != CACHE_INDEX_NAME
            )
        except OSError:
            return []

    def describe(self) -> str:
        files = self.archives()
        total = 0
        for path in files:
            try:
                total += path.stat().st_size
            except OSError:
                continue
        megabytes = total / (1024 * 1024)
        packages = {normalize_package_name(entry.get('package', '')) for entry in self.entries.values()}
        packages.discard('')
        return f"Cache content: {len(files)} archives, {len(packages)} packages, {megabytes:.1f} MB"

    def lookup(self, package: str, version: str) -> Optional[Tuple[Path, str]]:
        wanted_name = normalize_package_name(package)
        found: List[Path] = []

        try:
            candidates = sorted(
                path for path in self.root.iterdir()
                if path.is_file() and path.name != CACHE_INDEX_NAME
            )
        except OSError:
            return None

        for path in candidates:
            parsed = parse_archive_filename(path.name)
            if parsed is None:
                continue
            parsed_name, parsed_version = parsed
            if parsed_name != wanted_name:
                continue
            if version != ANY_VERSION and parsed_version != version:
                continue

            if not self.is_usable(path):
                self.invalidate(path)
                continue

            if path.name not in self.entries:
                self.register(path, parsed_name, parsed_version, 'external')
            found.append(path)

        return select_archive(found)


def verify_cache(storage_root: Path, verify: bool) -> int:
    cache_root = storage_root / PACKAGES_DIR_NAME
    if not cache_root.is_dir():
        print_warning(f"Cache directory does not exist: {cache_root}")
        return 0

    cache = ArchiveCache(cache_root, verify=verify)
    archives = cache.archives()
    print_info(f"Checking {len(archives)} archives in {cache_root}")

    healthy = 0
    removed = 0
    total_bytes = 0

    for path in archives:
        if cache.is_usable(path):
            healthy += 1
            try:
                total_bytes += path.stat().st_size
            except OSError:
                pass
            continue
        cache.invalidate(path)
        removed += 1

    known = {path.name for path in cache.archives()}
    stale = [name for name in cache.entries if name not in known]
    for name in stale:
        cache.drop(name)

    print_success(f"Usable archives: {healthy} ({total_bytes / (1024 * 1024):.1f} MB)")
    if removed:
        print_warning(f"Removed damaged archives: {removed}")
    if stale:
        print_warning(f"Dropped stale cache index entries: {len(stale)}")
    if not removed and not stale:
        print_success("Cache is consistent")
    return 0


def append_history(storage_root: Path, summary: Dict) -> None:
    record = {
        'started': summary.get('started'),
        'finished': summary.get('finished'),
        'elapsed': summary.get('elapsed'),
        'label': summary.get('run_label'),
        'search_directory': summary.get('search_directory'),
        'run_directory': summary.get('run_directory'),
        'tasks': summary.get('tasks', 0),
        'downloaded': summary.get('downloaded_this_run', 0),
        'reused': summary.get('reused', 0),
        'problems': len(summary.get('problems', [])),
        'resolved_unpinned': summary.get('resolved_unpinned', {}),
        'interrupted': bool(summary.get('interrupted')),
    }
    try:
        with open(storage_root / HISTORY_FILE_NAME, 'a', encoding='utf-8') as handle:
            handle.write(json.dumps(record, sort_keys=True) + '\n')
    except OSError as exc:
        print_warning(f"Failed to append run history: {exc}")


def attempt_record(result: AdapterResult) -> Dict:
    return {
        'source': result.adapter,
        'success': result.success,
        'duration': round(result.duration, 3),
        'rate_limited': result.rate_limited,
        'error': result.error or '',
    }


def download_package(dependency: Dependency, version: str, cache: ArchiveCache,
                     chain: AdapterChain, tracker: DownloadTracker,
                     exiter: GracefulExiter, timeout: int,
                     refresh: bool) -> Tuple[bool, str, Dict]:
    label = 'latest' if version == ANY_VERSION else version
    metadata: Dict = {
        'package': dependency.name,
        'version': version,
        'source_projects': list(dependency.projects),
        'timestamp': datetime.now().isoformat(),
        'success': False,
        'cached': False,
        'cancelled': False,
        'rate_limited': False,
        'source': None,
        'attempts': [],
        'files': [],
        'extras': tuple(sorted(dependency.extras)),
        'resolved_version': None,
        'error': None,
    }

    if exiter.is_shutdown_requested():
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {dependency.name} ({label})", metadata

    if not refresh:
        hit = cache.lookup(dependency.name, version)
        if hit is not None:
            cached_path, resolved_version = hit
            metadata.update({
                'success': True,
                'cached': True,
                'source': CACHE_SOURCE_NAME,
                'files': [cached_path.name],
                'resolved_version': resolved_version,
            })
            tracker.update(True)
            return True, f"Reused {dependency.name} ({resolved_version}) from cache", metadata

    time.sleep(random.uniform(0.1, 0.3))

    if exiter.is_shutdown_requested():
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {dependency.name} ({label})", metadata

    try:
        staging = Path(tempfile.mkdtemp(prefix=f".{STAGING_PREFIX}{dependency.name.lower()}-", dir=str(cache.root)))
    except OSError as exc:
        metadata['error'] = str(exc)
        tracker.update(False)
        return False, f"Cannot create a staging directory in the cache: {exc}", metadata

    request = DownloadRequest(
        name=dependency.name,
        version=version,
        extras=tuple(sorted(dependency.extras)),
        destination=staging,
    )

    try:
        result, attempts = chain.fetch(request, timeout, exiter)
        metadata['attempts'] = [attempt_record(item) for item in attempts]
        metadata['rate_limited'] = any(item.rate_limited for item in attempts)

        staged = sorted(path for path in staging.iterdir() if path.is_file()) if staging.is_dir() else []

        if result.success and staged:
            stored: List[Path] = []
            for path in staged:
                target = cache.root / path.name
                try:
                    if target.exists():
                        target.unlink()
                    shutil.move(str(path), str(target))
                except OSError as exc:
                    metadata['error'] = str(exc)
                    continue
                parsed = parse_archive_filename(target.name)
                archive_version = parsed[1] if parsed else version
                cache.register(target, dependency.name, archive_version, result.adapter)
                stored.append(target)

            if stored:
                best = select_archive(stored)
                metadata.update({
                    'success': True,
                    'source': result.adapter,
                    'files': [path.name for path in stored],
                    'resolved_version': best[1] if best else version,
                })
                tracker.update(True)
                resolved_label = metadata['resolved_version'] or label
                return True, f"Downloaded {dependency.name} ({resolved_label}) from {result.adapter}", metadata

            tracker.update(False)
            return False, f"Cannot store {dependency.name} ({label}) in the cache: {metadata['error']}", metadata

        if result.success:
            existing = cache.lookup(dependency.name, version)
            if existing is not None:
                existing_path, resolved_version = existing
                metadata.update({
                    'success': True,
                    'cached': True,
                    'source': CACHE_SOURCE_NAME,
                    'files': [existing_path.name],
                    'resolved_version': resolved_version,
                })
                tracker.update(True)
                return True, f"Reused {dependency.name} ({resolved_version}) from cache", metadata

            metadata['error'] = 'pip reported success but no archive appeared in the staging directory'
            tracker.update(False)
            return False, f"No archive produced for {dependency.name} ({label})", metadata

        metadata['error'] = result.error or 'unknown error'
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    if exiter.is_shutdown_requested():
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {dependency.name} ({label})", metadata

    tracker.update(False)

    if metadata['rate_limited']:
        return False, f"Rate limited: {dependency.name} ({label})", metadata
    return False, f"Download error {dependency.name} ({label}): {metadata['error'][:120]}", metadata


def download_all_packages(tasks: Sequence[Tuple[Dependency, str]], cache: ArchiveCache,
                          max_workers: int, exiter: GracefulExiter,
                          chain: AdapterChain, timeout: int, run_dir: Path,
                          refresh: bool):
    tracker = DownloadTracker()
    tracker.total = len(tasks)

    all_metadata: List[Dict] = []
    failed_packages: List[str] = []
    rate_limited_packages: List[str] = []
    cancelled_packages: List[str] = []

    print_info(f"Starting download of {len(tasks)} packages into the shared cache {cache.root}")
    print_info(f"Sources: {', '.join(chain.names())}")

    randomized = list(tasks)
    random.shuffle(randomized)

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
    exiter.set_executor(executor)
    try:
        future_to_task = {}

        for dependency, version in randomized:
            if exiter.is_shutdown_requested():
                break
            future = executor.submit(
                download_package, dependency, version, cache,
                chain, tracker, exiter, timeout, refresh,
            )
            exiter.add_future(future)
            future_to_task[future] = (dependency.name, version)

        pending: Set[concurrent.futures.Future] = set(future_to_task)

        while pending:
            if exiter.is_shutdown_requested():
                for future in pending:
                    future.cancel()
                break

            done, pending = concurrent.futures.wait(
                pending,
                timeout=SHUTDOWN_POLL_INTERVAL,
                return_when=concurrent.futures.FIRST_COMPLETED,
            )

            for future in done:
                package_name, version = future_to_task[future]
                label = 'latest' if version == ANY_VERSION else version

                try:
                    success, message, metadata = future.result()
                    all_metadata.append(metadata)

                    if metadata.get('cancelled', False):
                        print_warning(f"{tracker.get_progress_string()} {message}")
                        cancelled_packages.append(f"{package_name} ({label})")
                    elif success:
                        print_success(f"{tracker.get_progress_string()} {message}")
                    else:
                        print_error(f"{tracker.get_progress_string()} {message}")
                        failed_packages.append(f"{package_name} ({label})")
                        if metadata.get('rate_limited', False):
                            rate_limited_packages.append(f"{package_name} ({label})")

                except concurrent.futures.CancelledError:
                    print_warning(f"{tracker.get_progress_string()} Cancelled {package_name} ({label})")
                    cancelled_packages.append(f"{package_name} ({label})")
                    tracker.update(False, cancelled=True)
                except Exception as exc:
                    print_error(f"{tracker.get_progress_string()} Error while processing {package_name}: {exc}")
                    failed_packages.append(f"{package_name} ({label})")
                    tracker.update(False)
    finally:
        executor.shutdown(wait=not exiter.is_shutdown_requested(), cancel_futures=True)

    processed = {
        (str(item.get('package', '')).lower(), str(item.get('version', '')))
        for item in all_metadata
    }
    not_attempted: List[Dict] = [
        {
            'status': 'not attempted',
            'package': dependency.name,
            'version': 'latest' if version == ANY_VERSION else version,
            'error': 'run stopped before the task was processed',
        }
        for dependency, version in tasks
        if (dependency.name.lower(), version) not in processed
    ]

    global_report = {
        'timestamp': datetime.now().isoformat(),
        'run_directory': str(run_dir),
        'sources': chain.describe(),
        'total_packages': len(tasks),
        'successful': len(tasks) - len(failed_packages) - len(cancelled_packages) - len(not_attempted),
        'failed': len(failed_packages),
        'rate_limited': len(rate_limited_packages),
        'cancelled': len(cancelled_packages),
        'not_attempted': len(not_attempted),
        'packages': all_metadata,
    }
    report_path = run_dir / GLOBAL_REPORT_NAME
    write_report(report_path, global_report)
    print_success(f"Machine readable report saved to {report_path}")

    return failed_packages, rate_limited_packages, cancelled_packages, all_metadata, not_attempted


def format_requirement_line(name: str, extras: Set[str], version: str) -> str:
    base = name
    if extras:
        base = f"{name}[{','.join(sorted(extras))}]"
    if version == ANY_VERSION:
        return base
    return f"{base}=={version}"


def write_all_requirements(run_dir: Path, dependencies: Dict[str, Dependency],
                          resolved: Dict[str, str]) -> None:
    try:
        all_req_path = run_dir / ALL_REQUIREMENTS_NAME
        with open(all_req_path, 'w') as handle:
            for dependency in sorted(dependencies.values(), key=lambda item: item.name.lower()):
                projects = ', '.join(dependency.projects)
                for version in sorted(dependency.versions):
                    if version == ANY_VERSION:
                        resolved_version = resolved.get(normalize_package_name(dependency.name))
                        line = format_requirement_line(dependency.name, dependency.extras, resolved_version or ANY_VERSION)
                        note = f"unpinned, resolved {resolved_version}" if resolved_version else "unpinned, not resolved"
                    else:
                        line = format_requirement_line(dependency.name, dependency.extras, version)
                        note = f"pinned {version}"
                    handle.write(f"{line}  # {note}; from projects: {projects}\n")
        print_success(f"Combined requirements file written to {all_req_path}")
    except OSError as exc:
        print_warning(f"Failed to write combined requirements file: {exc}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='Collect dependencies from requirements.txt files and download their archives.',
    )
    parser.add_argument('directory', nargs='?', help='directory to search for requirements.txt')
    parser.add_argument('--output', '-o', help=f'storage root (default ~/{STORAGE_DIR_NAME})')
    parser.add_argument('--workers', '-w', type=int, help='number of download threads (default CPU x2)')
    parser.add_argument('--refresh', action='store_true', help='ignore the cache and download every package again')
    parser.add_argument('--verify-cache', action='store_true', help='validate the archive cache, drop damaged archives and exit')
    parser.add_argument('--no-verify', action='store_true', help='check only file size of cached archives, skip sha256 and integrity checks')
    parser.add_argument('--resume', '-r', action='store_true', help='deprecated, the archive cache is reused automatically')
    parser.add_argument('--index-url', '-i', help=f'primary package index; when set, no fallback sources are used (default {DEFAULT_INDEX_URL})')
    parser.add_argument('--mirror', '-m', action='append', help='additional index URL tried after the primary one, repeatable')
    parser.add_argument('--find-links', '-f', action='append', help='local directory with wheel files, tried first, repeatable')
    parser.add_argument('--no-fallback', action='store_true', help='disable the built-in mirror list')
    parser.add_argument('--offline', action='store_true', help='use only --find-links, no network sources')
    parser.add_argument('--timeout', type=int, default=DOWNLOAD_TIMEOUT, help=f'per package download timeout in seconds (default {DOWNLOAD_TIMEOUT})')
    parser.add_argument('--version', action='version', version=f'smart-pip-collector {__version__}')
    return parser


def run_collection(args, exiter: GracefulExiter, storage_root: Path,
                   run_dir: Path, summary: Dict, start_time: float) -> None:
    requirements_files = find_requirements_files(args.directory)
    if not requirements_files:
        print_error("No requirements.txt files found")
        sys.exit(1)
    summary['requirements_files'] = len(requirements_files)
    print_success(f"{len(requirements_files)} requirements.txt files found")

    dependencies = collect_dependencies(requirements_files)
    if not dependencies:
        print_error("No dependencies found")
        sys.exit(1)

    total_variants = sum(len(dependency.versions) for dependency in dependencies.values())
    summary['unique_packages'] = len(dependencies)
    summary['variants'] = total_variants
    print_success(f"{len(dependencies)} unique packages collected ({total_variants} variants)")

    print_info("Resolved packages:")
    for dependency in sorted(dependencies.values(), key=lambda item: item.name.lower()):
        print_colored(f"  {dependency.name}: [{', '.join(sorted(dependency.versions))}]", Colors.CYAN)

    chain = build_chain(args)
    if not chain:
        print_error("No download sources configured")
        sys.exit(1)
    summary['sources'] = chain.describe()
    print_info("Download sources in order:")
    for position, description in enumerate(summary['sources'], 1):
        print_colored(f"  {position}. {description}", Colors.CYAN)

    if args.resume:
        print_info("--resume is deprecated: cached archives are reused automatically")

    max_workers = args.workers if args.workers else get_optimal_workers()

    tasks = [(dependency, version) for dependency in dependencies.values() for version in dependency.versions]
    summary['tasks'] = len(tasks)

    cache = ArchiveCache(storage_root / PACKAGES_DIR_NAME, verify=not args.no_verify)
    print_info(f"Archive cache: {cache.root} ({'verified' if cache.verify else 'size and structure only'})")
    print_info(cache.describe())

    (failed_packages, rate_limited_packages, cancelled_packages,
     all_metadata, not_attempted) = download_all_packages(
        tasks, cache, max_workers, exiter, chain, args.timeout, run_dir, args.refresh,
    )

    downloaded, problems = summarize_metadata(all_metadata)
    summary['downloaded'] = downloaded
    summary['reused'] = sum(1 for item in all_metadata if item.get('cached'))
    summary['downloaded_this_run'] = len(downloaded) - summary['reused']
    summary['problems'] = problems + not_attempted
    summary['source_usage'] = count_sources(all_metadata)

    resolved: Dict[str, str] = {}
    for metadata in all_metadata:
        if not metadata.get('success') or metadata.get('version') != ANY_VERSION:
            continue
        resolved_version = metadata.get('resolved_version')
        if resolved_version:
            resolved[normalize_package_name(str(metadata.get('package', '')))] = str(resolved_version)
    summary['resolved_unpinned'] = resolved

    write_all_requirements(run_dir, dependencies, resolved)

    elapsed_time = time.time() - start_time

    print_header("FINAL REPORT")
    print_info(f"Elapsed time: {format_duration(elapsed_time)}")
    print_success(f"Packages requested: {len(tasks)}")
    print_success(f"Downloaded successfully in this run: {len(downloaded)} of {len(tasks)}")

    if rate_limited_packages:
        print_warning(f"Rate limited: {len(rate_limited_packages)}")
    if cancelled_packages:
        print_warning(f"Cancelled: {len(cancelled_packages)}")
    if not_attempted:
        print_warning(f"Not attempted: {len(not_attempted)}")
    if failed_packages:
        print_error(f"Failed: {len(failed_packages)}")

    if cancelled_packages:
        print_warning("Cancelled packages:")
        for package in cancelled_packages[:5]:
            print_colored(f"  - {package}", Colors.WARNING)
        if len(cancelled_packages) > 5:
            print_colored(f"  ... and {len(cancelled_packages) - 5} more", Colors.WARNING)

    if rate_limited_packages:
        print_warning("Rate limited packages, retry later with --resume:")
        for package in rate_limited_packages[:5]:
            print_colored(f"  - {package}", Colors.WARNING)
        if len(rate_limited_packages) > 5:
            print_colored(f"  ... and {len(rate_limited_packages) - 5} more", Colors.WARNING)

    if failed_packages:
        print_error(f"Failed packages ({len(failed_packages)}):")
        for package in failed_packages[:10]:
            print_colored(f"  - {package}", Colors.FAIL)
        if len(failed_packages) > 10:
            print_colored(f"  ... and {len(failed_packages) - 10} more, see the run report", Colors.FAIL)

        if not exiter.is_shutdown_requested():
            print_info("To retry failed packages, run the same command again:")
            print_colored(
                f"  {sys.argv[0]} {args.directory} --output {storage_root}",
                Colors.CYAN,
            )

    if not_attempted:
        print_warning(f"Packages not attempted ({len(not_attempted)}):")
        for item in not_attempted[:5]:
            print_colored(f"  - {item['package']} ({item['version']})", Colors.WARNING)
        if len(not_attempted) > 5:
            print_colored(f"  ... and {len(not_attempted) - 5} more", Colors.WARNING)

    if len(downloaded) == len(tasks) and not exiter.is_shutdown_requested():
        print_success("All packages downloaded successfully")

    if exiter.is_shutdown_requested():
        print_warning("Download interrupted by user, rerun with --resume to continue")

    print_info(f"Run reports are stored in: {run_dir}")
    print_info(f"Archives are stored in the shared cache: {cache.root}")
    print_info("Offline installation of the collected set:")
    print_colored(
        f"  python -m pip install --no-index --find-links {cache.root} -r {run_dir / ALL_REQUIREMENTS_NAME}",
        Colors.GREEN,
    )
    print_info("Use --refresh to ignore cached archives and download them again")


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.verify_cache and args.directory is None:
        args.directory = os.getcwd()

    if args.directory is None:
        print_error("A directory to scan is required")
        sys.exit(1)

    if not os.path.isdir(args.directory):
        print_error(f"The directory does not exist: {args.directory}")
        sys.exit(1)

    if args.workers is not None and args.workers < 1:
        print_error(f"Invalid worker count: {args.workers}")
        sys.exit(1)

    if args.timeout < 1:
        print_error(f"Invalid timeout: {args.timeout}")
        sys.exit(1)

    start_time = time.time()
    exiter = GracefulExiter()

    print_header("SMART PIP COLLECTOR")
    print_info(f"Version: {__version__}")
    print_info(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    storage_root = Path(args.output).expanduser().absolute() if args.output else Path.home() / STORAGE_DIR_NAME
    run_label = run_label_for(args.directory)
    print_info(f"Storage root: {storage_root}")

    try:
        storage_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print_error(f"Failed to create directory {storage_root}: {exc}")
        sys.exit(1)

    if args.verify_cache:
        print_header("CACHE CHECK")
        sys.exit(verify_cache(storage_root, not args.no_verify))

    try:
        run_dir = create_run_dir(storage_root, run_label)
    except OSError as exc:
        print_error(f"Failed to create run directory under {storage_root}: {exc}")
        sys.exit(1)

    logger = RunLogger(run_dir / RUN_LOG_NAME)
    logger.attach()

    summary: Dict = {
        'storage_root': str(storage_root),
        'run_directory': str(run_dir),
        'run_label': run_label,
        'started': datetime.now().isoformat(timespec='seconds'),
        'search_directory': str(Path(args.directory).expanduser().absolute()),
        'sources': [],
        'requirements_files': 0,
        'unique_packages': 0,
        'variants': 0,
        'tasks': 0,
        'reused': 0,
        'downloaded_this_run': 0,
        'downloaded': [],
        'problems': [],
        'interrupted': False,
    }

    try:
        print_info(f"Run directory: {run_dir}")
        run_collection(args, exiter, storage_root, run_dir, summary, start_time)
    finally:
        summary['finished'] = datetime.now().isoformat(timespec='seconds')
        summary['elapsed'] = format_duration(time.time() - start_time)
        summary['interrupted'] = exiter.is_shutdown_requested()
        append_history(storage_root, summary)
        write_run_artifacts(run_dir, summary)
        logger.detach()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print_warning("\nInterrupted by user")
        sys.exit(0)
    except Exception as exc:
        print_error(f"Unhandled error: {exc}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
