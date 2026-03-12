"""
ViralCut — SQLite database
"""
import datetime
from pathlib import Path
from sqlalchemy import create_engine, Column, String, Integer, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker

DB_PATH = Path(__file__).parent / "viralcut.db"
engine  = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base    = declarative_base()

JOB_TTL_HOURS = 2   # Клипы удаляются через 2 часа


class Job(Base):
    __tablename__ = "jobs"

    id          = Column(String,   primary_key=True)
    source      = Column(String,   nullable=False)
    source_type = Column(String,   nullable=False)
    status      = Column(String,   default="pending")
    clips_count = Column(Integer,  default=0)
    created_at  = Column(DateTime, default=datetime.datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    expires_at  = Column(DateTime, nullable=True)
    error_msg   = Column(Text,     nullable=True)
    output_dir  = Column(String,   nullable=True)
    log         = Column(Text,     default="")


def init_db():
    Base.metadata.create_all(engine)


def create_job(job_id: str, source: str, source_type: str, output_dir: str) -> Job:
    with Session() as s:
        job = Job(
            id=job_id, source=source, source_type=source_type,
            output_dir=output_dir,
            expires_at=datetime.datetime.utcnow() + datetime.timedelta(hours=JOB_TTL_HOURS)
        )
        s.add(job)
        s.commit()
        s.refresh(job)
        return job


def update_job(job_id: str, **kwargs):
    with Session() as s:
        job = s.query(Job).filter_by(id=job_id).first()
        if not job:
            return
        for k, v in kwargs.items():
            setattr(job, k, v)
        if kwargs.get("status") in ("done", "error"):
            job.finished_at = datetime.datetime.utcnow()
        s.commit()


def append_job_log(job_id: str, line: str):
    with Session() as s:
        job = s.query(Job).filter_by(id=job_id).first()
        if job:
            job.log = (job.log or "") + line + "\n"
            s.commit()


def get_job(job_id: str) -> Job | None:
    with Session() as s:
        job = s.query(Job).filter_by(id=job_id).first()
        if job:
            s.expunge(job)
        return job


def get_expired_jobs() -> list[Job]:
    now = datetime.datetime.utcnow()
    with Session() as s:
        jobs = (s.query(Job)
                  .filter(Job.expires_at <= now,
                          Job.status.notin_(["deleted", "pending"]))
                  .all())
        for j in jobs:
            s.expunge(j)
        return jobs
