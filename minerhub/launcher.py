from __future__ import annotations

import sys


def main() -> int:
    if "--vault-helper" in sys.argv[1:]:
        from minerhub.vault_helper import main as vault_helper_main

        return vault_helper_main()
    if "--dendra-log-follower" in sys.argv[1:]:
        from minerhub.dendra_logs import main as dendra_logs_main

        return dendra_logs_main(sys.argv[2:])
    from minerhub.gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
