"""One-time connection to an existing, initialized personal voice repo."""

from .cloud import PrivateLibrary
from .config import Problem, Settings

if __name__ == "__main__":
    try:
        print("已绑定私有仓库", PrivateLibrary(Settings().binding).bind())
    except Problem as error:
        raise SystemExit(str(error)) from None
