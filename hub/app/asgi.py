import logging

from app.main import create_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
)
# One line per probe, every minute, for every service: not worth a log.
logging.getLogger("httpx").setLevel(logging.WARNING)

app = create_app()
