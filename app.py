"""
App for collecting all dependencies from requirements.txt files in a specified directory
and downloading their archives for local installation.
"""
import os
import sys
import re
import json
import threading
import concurrent.futures
import subprocess
import time
import random
import signal
import argparse
from pathlib import Path
from collections import defaultdict
from datetime import datetime
from typing import Dict, Set, Tuple, List, Optional, Any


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
        signal.signal(signal.SIGINT, self.exit_gracefully)
        signal.signal(signal.SIGTERM, self.exit_gracefully)
    
    def exit_gracefully(self, signum, frame):
        if self.shutdown:
            print_colored("\nForce exit...", Colors.FAIL)
            sys.exit(1)
        
        print_colored("\n\nShutdown requested. Stopping all downloads...", Colors.WARNING)
        self.shutdown = True
        
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
        
        for future in self.futures:
            future.cancel()
    
    def is_shutdown_requested(self):
        return self.shutdown
    
    def set_executor(self, executor):
        self.executor = executor
    
    def add_future(self, future):
        self.futures.append(future)

def print_colored(message: str, color: str = '', end: str = '\n'):
    timestamp = datetime.now().strftime('%H:%M:%S')
    print(f"{color}[{timestamp}] {message}{Colors.ENDC}", end=end, flush=True)

def print_success(message: str):
    print_colored(f"✓ {message}", Colors.GREEN)

def print_info(message: str):
    print_colored(f"ℹ {message}", Colors.CYAN)

def print_warning(message: str):
    print_colored(f"⚠ {message}", Colors.WARNING)

def print_error(message: str):
    print_colored(f"✗ {message}", Colors.FAIL)

def print_header(message: str):
    print_colored(f"{'=' * 60}", Colors.BLUE)
    print_colored(f"{message}", Colors.BOLD + Colors.BLUE)
    print_colored(f"{'=' * 60}", Colors.BLUE)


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


def parse_requirement(line: str) -> Tuple[Optional[str], Optional[str]]:
    line = line.strip()

    if not line or line.startswith('#'):
        return None, None

    if line.startswith('git+') or line.startswith('-e git+') or line.startswith('http'):
        print_warning(f"Skipping a non-standard dependency: {line}")
        return None, None

    if '#' in line:
        line = line[:line.index('#')].strip()

    version_patterns = [
        r'==([^<>=~!]+)',
        r'>([^<>=~!]+)',
        r'<([^<>=~!]+)',
        r'>=([^<>=~!]+)',
        r'<=([^<>=~!]+)',
        r'~=([^<>=~!]+)',
        r'!=([^<>=~!]+)'
    ]

    package_name = line
    version = None

    for pattern in version_patterns:
        match = re.search(pattern, line)
        if match:
            package_name = re.split(r'[<>=~!]', line)[0].strip()
            version = match.group(1).strip()
            break

    package_name = re.sub(r'[^a-zA-Z0-9\-_.]', '', package_name)

    if not package_name:
        return None, None

    return package_name, version


def find_requirements_files(directory: str) -> List[str]:
    requirements_files = []
    directory_path = Path(directory)

    print_info(f"Searching for requirements.txt files in {directory}...")

    for path in directory_path.rglob('requirements.txt'):
        requirements_files.append(str(path))
        print_colored(f"  Found: {path}", Colors.CYAN)

    return requirements_files


def get_project_name_from_path(file_path: str) -> str:
    path = Path(file_path)
    return path.parent.name


def collect_dependencies(requirements_files: List[str]) -> Dict[str, Tuple[Set[str], List[str]]]:
    dependencies = defaultdict(lambda: (set(), []))

    for file_path in requirements_files:
        project_name = get_project_name_from_path(file_path)
        print_info(f"Processing {file_path}...")

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                for line_num, line in enumerate(f, 1):
                    package, version = parse_requirement(line)

                    if package:
                        versions_set, projects_list = dependencies[package]

                        if version:
                            versions_set.add(version)
                            print_colored(f"    Added {package}=={version}", Colors.GREEN)
                        else:
                            versions_set.add("any")
                            print_colored(f"    Added {package} (no version)", Colors.WARNING)

                        if project_name not in projects_list:
                            projects_list.append(project_name)

                    elif line.strip() and not line.startswith('#'):
                        print_warning(f"    Line {line_num}: '{line.strip()}' not recognized")

        except Exception as e:
            print_error(f"Error while reading {file_path}: {e}")

    return dependencies


def get_optimal_workers() -> int:
    try:
        cpu_count = os.cpu_count() or 4
        workers = min(cpu_count, 4)
        print_info(f"Using {workers} threads")
        return workers
    except Exception:
        return 2


def is_rate_limited(error_message: str) -> bool:
    rate_limit_patterns = [
        '429',
        'too many requests',
        'rate limit',
        'timeout',
        'connection refused',
        'connection reset'
    ]
    error_lower = error_message.lower()
    return any(pattern in error_lower for pattern in rate_limit_patterns)


def download_package(package_name: str, version: str, target_dir: Path, 
                     source_projects: List[str], tracker: DownloadTracker,
                     exiter: GracefulExiter, delay: float = 1.0) -> Tuple[bool, str, Dict[str, Any]]:
    
    metadata = {
        'package': package_name,
        'version': version,
        'source_projects': source_projects,
        'timestamp': datetime.now().isoformat(),
        'success': False,
        'error': None,
        'files': [],
        'cancelled': False
    }
    
    if exiter.is_shutdown_requested():
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {package_name} ({version})", metadata
    
    time.sleep(delay + random.uniform(0.5, 1.5))
    
    if exiter.is_shutdown_requested():
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {package_name} ({version})", metadata
    
    try:
        package_dir = target_dir / package_name
        package_dir.mkdir(parents=True, exist_ok=True)

        if version == "any":
            cmd = [
                sys.executable, '-m', 'pip', 'download',
                '--dest', str(package_dir),
                package_name,
                '--no-deps',
                '--timeout', '30',
                '--retries', '3'
            ]
            version_str = "latest"
            version_dir = package_dir
        else:
            version_dir = package_dir / version
            version_dir.mkdir(parents=True, exist_ok=True)

            cmd = [
                sys.executable, '-m', 'pip', 'download',
                '--dest', str(version_dir),
                f"{package_name}=={version}",
                '--no-deps',
                '--timeout', '30',
                '--retries', '3'
            ]
            version_str = version

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        
        downloaded_files = list(version_dir.glob('*'))
        metadata['files'] = [str(f.name) for f in downloaded_files]

        if result.returncode == 0:
            metadata['success'] = True
            
            report_data = {
                'package': package_name,
                'version': version,
                'download_time': datetime.now().isoformat(),
                'source_projects': source_projects,
                'status': 'success',
                'files': metadata['files']
            }
            report_path = version_dir / '.download_report.json'
            with open(report_path, 'w') as f:
                json.dump(report_data, f, indent=2)
            
            tracker.update(True)
            return True, f"Downloaded successfully {package_name} ({version_str})", metadata
        else:
            error_msg = result.stderr.strip() or result.stdout.strip()
            metadata['error'] = error_msg[:200]
            
            is_rate_limited_error = is_rate_limited(error_msg)
            
            report_data = {
                'package': package_name,
                'version': version,
                'download_time': datetime.now().isoformat(),
                'source_projects': source_projects,
                'status': 'failed',
                'error': error_msg[:200],
                'rate_limited': is_rate_limited_error,
                'files': metadata['files']
            }
            report_path = version_dir / '.error_report.json' if version != "any" else package_dir / '.error_report.json'
            with open(report_path, 'w') as f:
                json.dump(report_data, f, indent=2)
            
            tracker.update(False)
            
            if is_rate_limited_error:
                return False, f"Rate limited for {package_name} ({version_str})", metadata
            else:
                return False, f"Download error {package_name} ({version_str}): {error_msg[:100]}", metadata

    except subprocess.TimeoutExpired:
        metadata['error'] = "Download timeout (300s)"
        tracker.update(False)
        return False, f"Timeout downloading {package_name} ({version_str})", metadata
    except concurrent.futures.CancelledError:
        metadata['cancelled'] = True
        tracker.update(False, cancelled=True)
        return False, f"Cancelled {package_name} ({version})", metadata
    except Exception as e:
        metadata['error'] = str(e)
        tracker.update(False)
        return False, f"Exception when downloading {package_name}: {str(e)}", metadata


def download_all_packages(dependencies: Dict[str, Tuple[Set[str], List[str]]], 
                         target_dir: Path, max_workers: int, exiter: GracefulExiter):
    
    total_packages = sum(len(versions) for versions, _ in dependencies.values())
    tracker = DownloadTracker()
    tracker.total = total_packages
    
    all_metadata = []
    failed_packages = []
    rate_limited_packages = []
    cancelled_packages = []

    print_info(f"Starting downloading {total_packages} packages to {target_dir}")
    print_info(f"Using {max_workers} threads")

    download_tasks = []
    for package_name, (versions, projects) in dependencies.items():
        for version in versions:
            download_tasks.append((package_name, version, projects))

    random.shuffle(download_tasks)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        exiter.set_executor(executor)
        future_to_task = {}
        
        for i, (package_name, version, projects) in enumerate(download_tasks):
            if exiter.is_shutdown_requested():
                break
            delay = 1.0 + (i // 50)
            future = executor.submit(download_package, package_name, version, target_dir, projects, tracker, exiter, delay)
            exiter.add_future(future)
            future_to_task[future] = (package_name, version)

        for future in concurrent.futures.as_completed(list(future_to_task.keys())):
            if exiter.is_shutdown_requested():
                for f in future_to_task:
                    f.cancel()
                break
                
            package_name, version = future_to_task[future]

            try:
                success, message, metadata = future.result(timeout=320)
                all_metadata.append(metadata)

                if metadata.get('cancelled', False):
                    print_warning(f"{tracker.get_progress_string()} {message}")
                    cancelled_packages.append(f"{package_name} ({version})")
                elif success:
                    print_success(f"{tracker.get_progress_string()} {message}")
                else:
                    print_error(f"{tracker.get_progress_string()} {message}")
                    failed_packages.append(f"{package_name} ({version})")
                    if metadata.get('rate_limited', False):
                        rate_limited_packages.append(f"{package_name} ({version})")

            except concurrent.futures.CancelledError:
                print_warning(f"{tracker.get_progress_string()} Cancelled {package_name} ({version})")
                cancelled_packages.append(f"{package_name} ({version})")
                tracker.update(False, cancelled=True)
            except Exception as e:
                print_error(f"{tracker.get_progress_string()} Error while processing {package_name}: {str(e)}")
                failed_packages.append(f"{package_name} ({version})")
                tracker.update(False)
    
    try:
        global_report = {
            'timestamp': datetime.now().isoformat(),
            'total_packages': total_packages,
            'successful': total_packages - len(failed_packages) - len(cancelled_packages),
            'failed': len(failed_packages),
            'rate_limited': len(rate_limited_packages),
            'cancelled': len(cancelled_packages),
            'packages': all_metadata
        }
        report_path = target_dir / 'global_download_report.json'
        with open(report_path, 'w') as f:
            json.dump(global_report, f, indent=2)
        print_success(f"Global report saved to {report_path}")
    except Exception as e:
        print_warning(f"Failed to save global report: {e}")

    return failed_packages, rate_limited_packages, cancelled_packages, all_metadata


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', help='Search directory requirements.txt')
    parser.add_argument('--output', '-o', help='Directory for saving archives (default ~/pip_packages)')
    parser.add_argument('--workers', '-w', type=int, help='Number of threads to download')
    parser.add_argument('--delay', '-d', type=float, default=1.0, help='Base delay between requests in seconds (default: 1.0)')
    parser.add_argument('--resume', '-r', action='store_true', help='Resume failed downloads from previous run')

    args = parser.parse_args()

    start_time = time.time()
    exiter = GracefulExiter()

    print_header("PIP DEPENDENCY COLLECTION SCRIPT")
    print_info(f"Getting Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    if not os.path.isdir(args.directory):
        print_error(f"The directory does not exist: {args.directory}")
        sys.exit(1)

    if args.output:
        target_base = Path(args.output).expanduser().absolute()
    else:
        target_base = Path.home() / 'pip_packages'

    print_info(f"Target directory: {target_base}")

    existing_failed = []
    if args.resume and target_base.exists():
        report_path = target_base / 'global_download_report.json'
        if report_path.exists():
            try:
                with open(report_path, 'r') as f:
                    old_report = json.load(f)
                for pkg in old_report.get('packages', []):
                    if not pkg.get('success', False) and not pkg.get('cancelled', False):
                        existing_failed.append(f"{pkg['package']} ({pkg['version']})")
                print_info(f"Found {len(existing_failed)} failed packages from previous run")
            except:
                pass

    requirements_files = find_requirements_files(args.directory)

    if not requirements_files:
        print_error("No requirements.txt files found")
        sys.exit(1)

    print_success(f"{len(requirements_files)} requirements.txt files found")

    dependencies = collect_dependencies(requirements_files)

    total_packages = sum(len(versions) for versions, _ in dependencies.values())
    print_success(f"{len(dependencies)} unique packages collected ({total_packages} variants)")

    if not dependencies:
        print_error("No dependencies found")
        sys.exit(1)

    print_info("Found packages:")
    for package_name, (versions, _) in sorted(dependencies.items()):
        versions_str = ', '.join(sorted(versions))
        print_colored(f"  {package_name}: [{versions_str}]", Colors.CYAN)

    try:
        if target_base.exists():
            print_warning(f"Directory {target_base} already exists")
        else:
            target_base.mkdir(parents=True)
            print_success(f"Directory created {target_base}")
    except Exception as e:
        print_error(f"Failed to create directory{target_base}: {e}")
        sys.exit(1)

    if args.workers:
        max_workers = args.workers
        print_info(f"We use the specified number of threads: {max_workers}")
    else:
        max_workers = get_optimal_workers()

    print_info(f"Using base delay of {args.delay} seconds between requests")
    
    if args.resume and existing_failed:
        print_info("Resume mode: will retry failed packages")

    failed_packages, rate_limited_packages, cancelled_packages, all_metadata = download_all_packages(dependencies, target_base, max_workers, exiter)

    elapsed_time = time.time() - start_time
    hours = int(elapsed_time // 3600)
    minutes = int((elapsed_time % 3600) // 60)
    seconds = int(elapsed_time % 60)

    print_header("FINAL REPORT")
    print_info(f"Lead time: {hours:02d}:{minutes:02d}:{seconds:02d}")
    
    successful = total_packages - len(failed_packages) - len(cancelled_packages)
    print_success(f"Total packages to download: {total_packages}")
    print_success(f"Downloaded successfully: {successful}")
    
    if rate_limited_packages:
        print_warning(f"Rate limited: {len(rate_limited_packages)}")
    if cancelled_packages:
        print_warning(f"Cancelled: {len(cancelled_packages)}")
    if failed_packages:
        print_error(f"Failed downloads: {len(failed_packages)}")

    if cancelled_packages:
        print_warning("Cancelled packages:")
        for pkg in cancelled_packages[:5]:
            print_colored(f"  - {pkg}", Colors.WARNING)
        if len(cancelled_packages) > 5:
            print_colored(f"  ... and {len(cancelled_packages) - 5} more", Colors.WARNING)

    if rate_limited_packages:
        print_warning("Rate limited packages (try again later with --resume):")
        for pkg in rate_limited_packages[:5]:
            print_colored(f"  - {pkg}", Colors.WARNING)
        if len(rate_limited_packages) > 5:
            print_colored(f"  ... and {len(rate_limited_packages) - 5} more", Colors.WARNING)

    if failed_packages:
        print_error(f"Failed to download ({len(failed_packages)}):")
        for pkg in failed_packages[:10]:
            print_colored(f"  - {pkg}", Colors.FAIL)
        if len(failed_packages) > 10:
            print_colored(f"  ... and {len(failed_packages) - 10} more (see global report)", Colors.FAIL)
        
        if not exiter.is_shutdown_requested():
            print_info("\nTo resume failed downloads, run:")
            print_colored(f"  {sys.argv[0]} {args.directory} --output {target_base} --resume", Colors.CYAN)
    else:
        print_success("All packages downloaded successfully!")

    if exiter.is_shutdown_requested():
        print_warning("\nDownload was interrupted by user")
        print_info("To resume cancelled downloads, run with --resume")

    print_info(f"Packages are saved in: {target_base}")
    print_info(f"To install all packages, run:")
    print_colored(f"  pip install --no-index --find-links={target_base} -r <(cat {target_base}/all_requirements.txt)", Colors.GREEN)

    try:
        all_req_path = target_base / 'all_requirements.txt'
        with open(all_req_path, 'w') as f:
            for package_name, (versions, projects) in sorted(dependencies.items()):
                for version in sorted(versions):
                    if version == "any":
                        f.write(f"{package_name}  # from projects: {', '.join(projects)}\n")
                    else:
                        f.write(f"{package_name}=={version}  # from projects: {', '.join(projects)}\n")
        print_success(f"A common dependency file has been created: {all_req_path}")
    except Exception as e:
        print_warning(f"Failed to create shared dependency file: {e}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print_warning("\nUser interruption")
        sys.exit(0)
    except Exception as e:
        print_error(f"Unhandled error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
