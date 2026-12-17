"""The apply helper updating itself from the job finder site.

Before it starts and before each job, the helper asks the site for its newest release: a version
number and a SHA-256 checksum of each file. If any of its own files differ, it downloads the changed
ones, checks each against its checksum, puts them in place, and stops with UPDATED_EXIT_CODE;
start-helper.ps1 then installs any new requirements and starts it again with the new files.

Your helper key (helper-key.txt), the browser profile and the Python environment are never touched.
If the site can't be reached, the helper says so and carries on with the version it has.
"""
import hashlib
import shutil
from pathlib import Path

HELPER_FOLDER = Path(__file__).resolve().parent
DOWNLOAD_FOLDER = HELPER_FOLDER / ".update-download"
UPDATED_EXIT_CODE = 3                     # "start me again": see start-helper.ps1
RELEASE_FILE_ENDINGS = (".py", ".txt", ".ps1", ".cmd")
NEVER_REPLACED = {"helper-key.txt"}


def checksum_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def local_release_files() -> dict:
    """{file name: sha256} of this helper's own files."""
    return {path.name: checksum_of(path) for path in HELPER_FOLDER.iterdir()
            if path.is_file() and path.suffix in RELEASE_FILE_ENDINGS and path.name not in NEVER_REPLACED}


def update_if_needed(session, server_address: str) -> bool:
    """True when files were replaced (the helper should stop and be started again)."""
    try:
        response = session.get(f"{server_address}/api/helper/release", timeout=30)
        response.raise_for_status()
        release = response.json()
    except Exception as error:
        print(f"Couldn't check for a newer helper ({type(error).__name__}); carrying on with this version.")
        return False
    local_files = local_release_files()
    wanted_files = release["files"]
    changed = [name for name, checksum in wanted_files.items() if local_files.get(name) != checksum]
    removed = [name for name in local_files if name not in wanted_files]
    if not changed and not removed:
        return False

    print(f"A newer helper is on the site (version {release['version']}"
          f"{': ' + release['title'] if release.get('title') else ''}). Updating {', '.join(changed + removed)}...")
    shutil.rmtree(DOWNLOAD_FOLDER, ignore_errors=True)
    DOWNLOAD_FOLDER.mkdir()
    try:
        # Download and check everything first: a broken download changes nothing.
        for name in changed:
            if Path(name).name != name:
                raise ValueError(f"The site named a file with a folder in it: {name}")
            response = session.get(f"{server_address}/api/helper/release/files/{name}", timeout=60)
            response.raise_for_status()
            downloaded = DOWNLOAD_FOLDER / name
            downloaded.write_bytes(response.content)
            if checksum_of(downloaded) != wanted_files[name]:
                raise ValueError(f"{name} didn't match its checksum")
        for name in changed:
            shutil.move(str(DOWNLOAD_FOLDER / name), str(HELPER_FOLDER / name))
        for name in removed:
            (HELPER_FOLDER / name).unlink(missing_ok=True)
    except Exception as error:
        print(f"The update didn't work ({error}); carrying on with this version.")
        return False
    finally:
        shutil.rmtree(DOWNLOAD_FOLDER, ignore_errors=True)
    print("Updated. Starting again with the new version...")
    return True
