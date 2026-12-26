from __future__ import annotations

import sys


def main() -> int:
    if "--vault-helper" in sys.argv[1:]:
        from minerhub.vault_helper import main as vault_helper_main

        return vault_helper_main()
    from minerhub.gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
