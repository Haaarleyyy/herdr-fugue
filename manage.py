"""Install or remove FUGUE from a local source bundle."""
from pathlib import Path
import os, re, subprocess, sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "extension/data/fg-studio/engine"))
from installer import BRANCH, REPOSITORY, TARGETS, STORE, RECEIPT, manage as install


def source_revision(resources):
    # Use the upstream base even if the developer has local commits or edits.
    if not (resources / ".git").exists():
        # git archive substitutes the full commit when export-subst is supported.
        archive = "$Format:%H$"
        return archive if re.fullmatch("[0-9a-f]{40}", archive) else ""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=resources, timeout=5,
                                       stderr=subprocess.DEVNULL, text=True).strip()
    try:
        if git("config", "--get", "remote.origin.url").removesuffix(".git") == REPOSITORY.removesuffix(".git"):
            return git("merge-base", "HEAD", "refs/remotes/origin/" + BRANCH)
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def manage(root, home, action, resources=HERE, move=os.replace):
    revision = source_revision(resources) if action == "install" else ""
    return install(root, home, action, resources, move, revision=revision)


if __name__=="__main__":
    os.umask(0o077)
    if sys.version_info < (3,10):
        sys.exit("需要 Python 3.10 或更高版本。")
    if len(sys.argv)!=2 or sys.argv[1] not in ("install","remove"):
        sys.exit("用法  python3 manage.py install  或  python3 manage.py remove")
    try:
        home=Path.home()
        root=Path(os.environ.get("HERDR_APP_HOME") or home/".config/herdr-app").expanduser()
        print(manage(root,home,sys.argv[1]))
    except Exception as exc:
        print(str(exc)[:500] or "安装未完成。请检查目录权限。")
        sys.exit(1)
