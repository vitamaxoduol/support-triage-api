from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine

from support_triage.database import database_url
from support_triage.models import Base

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
url = database_url()
if not url:
    raise SystemExit("Set DATABASE_URL before running migrations.")

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
