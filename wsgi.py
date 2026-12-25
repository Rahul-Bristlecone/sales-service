from dotenv import load_dotenv

load_dotenv()

from sales_service import create_app  # noqa: E402  (environment must be loaded first)

app = create_app()
