from app.core.config import get_settings
from app.core.queue import arq_redis_settings
from app.tasks.company_search import run_company_search_job
from app.tasks.full_run import run_full_job
from app.tasks.mailing import run_mailing_job
from app.tasks.run_parser import run_parser_job


class WorkerSettings:
    functions = [
        run_parser_job,
        run_company_search_job,
        run_full_job,
        run_mailing_job,
    ]
    redis_settings = arq_redis_settings(get_settings())
    max_jobs = 2
    job_timeout = 60 * 60 * 4
    keep_result = 3600
    health_check_interval = 30
