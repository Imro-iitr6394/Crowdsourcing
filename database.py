from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base

# SQLite file will be created automatically in the project folder
DATABASE_URL = "sqlite:///./annotation.db"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}  # needed for SQLite only
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

Base = declarative_base()


def ensure_schema() -> None:
    """
    Applies lightweight SQLite-safe schema updates for existing local databases.
    """
    with engine.begin() as connection:
        inspector = inspect(connection)

        if inspector.has_table("annotations"):
            columns = {column["name"] for column in inspector.get_columns("annotations")}
            if "final_score" not in columns:
                connection.execute(text("ALTER TABLE annotations ADD COLUMN final_score FLOAT"))

            connection.execute(
                text(
                    """
                    UPDATE annotations
                    SET final_score = (
                        SELECT reviews.average_score
                        FROM reviews
                        WHERE reviews.annotation_id = annotations.id
                          AND reviews.average_score IS NOT NULL
                        LIMIT 1
                    )
                    WHERE final_score IS NULL
                    """
                )
            )


def get_db():
    """
    Dependency function used in FastAPI routes.
    Gives a database session and closes it after the request is done.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
