from __future__ import annotations

import sys


def main() -> int:
    args = list(sys.argv[1:])
    if "--vault-helper" in args:
        from minerhub.vault_helper import main as vault_helper_main

        index = args.index("--vault-helper")
        return vault_helper_main(args[index + 1 :])
    if "--dendra-log-follower" in args:
        from minerhub.dendra_logs import main as dendra_logs_main

        index = args.index("--dendra-log-follower")
        return dendra_logs_main(args[index + 1 :])
    from minerhub.gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
