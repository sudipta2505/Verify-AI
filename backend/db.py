import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

url = os.getenv("DATABASE_URL", "sqlite:///./verify.db")  # Neon/Supabase URL in production
if url.startswith("postgres://"):
    url = url.replace("postgres://", "postgresql://", 1)
if url.startswith("postgresql://"):
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
engine = create_engine(url, pool_pre_ping=True,
                       connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    with SessionLocal() as db:
        yield db


def add_missing_columns(bind=None):
    """create_all makes new tables but never changes existing ones: add new nullable columns.

    Only safe additions (nullable, or with a plain default); anything else needs a real migration.
    """
    bind = bind or engine
    names = inspect(bind).get_table_names()
    with bind.begin() as connection:
        for table in Base.metadata.sorted_tables:
            if table.name not in names:
                continue
            have = {column["name"] for column in inspect(connection).get_columns(table.name)}
            for column in table.columns:
                if column.name in have:
                    continue
                kind = column.type.compile(dialect=bind.dialect)
                default = ""
                if column.default is not None and getattr(column.default, "is_scalar", False):
                    default = f" DEFAULT {int(column.default.arg) if isinstance(column.default.arg, bool) else column.default.arg!r}"
                connection.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {kind}{default}'))
