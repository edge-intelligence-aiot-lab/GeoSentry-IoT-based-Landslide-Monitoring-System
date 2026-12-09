"""GeoSentry dashboard (manuscript 3.2.3, 3.3.4 and Table 3.6).

    python app.py        then open http://127.0.0.1:5000

Settings come from GEOSENTRY_* environment variables; see README.md.
"""

import logging

from geosentry.config import Settings
from geosentry.web import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    app = create_app(settings)
    # threaded: each open dashboard holds one Server-Sent Events connection.
    # No reloader: it would start a second simulator in the reloader's parent process.
    app.run(host=settings.host, port=settings.port, threaded=True, debug=False, use_reloader=False)
