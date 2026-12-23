# -*- coding: utf-8 -*-
"""Make provider clients share the truststore KADAS already uses.

KADAS for Windows bundles ``pip_system_certs``. At interpreter start it calls
``inject_into_ssl()`` on pip's vendored truststore, which replaces
``ssl.SSLContext`` so Python trusts the Windows certificate store.

``httpcore2`` (under ``httpx2``, used by openai 3.x and anthropic) imports the
standalone ``truststore``. That second copy takes the injected class for the
original ``ssl.SSLContext``, and setting ``verify_mode`` then recurses without
end. In a KADAS thread this overflows the C stack before Python can raise
``RecursionError``, and KADAS closes (0xc00000fd in ``python312.dll``).

The guard registers the injected copy as ``truststore``, so only one exists.
The Windows certificate store stays in use.
"""

import ssl
import sys


def share_injected_truststore() -> bool:
    """Alias ``truststore`` to the copy injected into ``ssl``, if there is one.

    Call before any provider client is imported.

    Returns:
        True if an injected truststore is now shared, False if ``ssl`` is
        unpatched and nothing had to be done.
    """
    module = ssl.SSLContext.__module__
    package, _, leaf = module.rpartition(".")
    if leaf != "_api" or package.rpartition(".")[2] != "truststore":
        return False
    injected = sys.modules.get(package)
    if injected is None:
        return False
    sys.modules["truststore"] = injected
    return True
