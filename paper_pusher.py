"""Run paper-pusher from a source checkout or standalone build."""
import os
import sys

from paperpusher.cli import main


if __name__ == "__main__":
    if getattr(sys, "frozen", False) and not os.environ.get("SSL_CERT_FILE"):
        import ssl
        if not ssl.get_default_verify_paths().cafile:
            import certifi
            os.environ["SSL_CERT_FILE"] = certifi.where()
    sys.exit(main())
