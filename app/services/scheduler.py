import logging
from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import Session, select
from app.database import engine
from app.models import AppConfig
from app.services.poller import poll_all_clusters

logger = logging.getLogger(__name__)

scheduler = BackgroundScheduler()

def get_scheduler_settings():
    """Reads scheduler settings from DB."""
    settings = {"interval": 15, "enable_vacuum": True, "namespace_cpu_auto_collect": True}
    try:
        with Session(engine) as session:
            # Interval
            c_int = session.get(AppConfig, "POLL_INTERVAL_MINUTES")
            if c_int: settings["interval"] = int(c_int.value)
            
            # Vacuum
            c_vac = session.get(AppConfig, "ENABLE_DB_VACUUM")
            if c_vac: settings["enable_vacuum"] = (c_vac.value.lower() == 'true')

            # Namespace CPU auto-collect
            c_nscpu = session.get(AppConfig, "NAMESPACE_CPU_AUTO_COLLECT")
            if c_nscpu is not None and c_nscpu.value is not None:
                settings["namespace_cpu_auto_collect"] = (c_nscpu.value.lower() == 'true')
    except Exception as e:
        logger.error(f"Error reading settings: {e}")
    
    return settings

def start_scheduler():
    """Starts the scheduler with the configured interval."""
    settings = get_scheduler_settings()
    logger.info(f"Initializing scheduler. Interval: {settings['interval']}m, Vacuum: {settings['enable_vacuum']}, NsCPU: {settings['namespace_cpu_auto_collect']}")
    
    # Add Poller Job with overlap protection so slow fleet polls never stack up
    scheduler.add_job(
        poll_all_clusters,
        'interval',
        minutes=settings['interval'],
        id='cluster_poller',
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=300,
    )
    
    # Add Namespace CPU Job only when enabled
    if settings['namespace_cpu_auto_collect']:
        from app.services.namespace_cpu import collect_namespace_cpu
        scheduler.add_job(
            collect_namespace_cpu, "cron", minute=15, timezone="UTC",
            id="namespace_cpu", replace_existing=True, coalesce=True, max_instances=1,
        )

    from app.services.maintenance import run_vacuum_task
    if settings['enable_vacuum']:
        scheduler.add_job(
            run_vacuum_task,
            'cron',
            day_of_week='sun',
            hour=0,
            minute=0,
            id='db_vacuum',
            replace_existing=True
        )
    
    if not scheduler.running:
        scheduler.start()

def refresh_jobs():
    """Updates jobs with new settings from DB."""
    settings = get_scheduler_settings()
    logger.info(f"Refreshing scheduler jobs. Settings: {settings}")
    
    try:
        # 1. Update Poller
        if scheduler.get_job('cluster_poller'):
            scheduler.reschedule_job('cluster_poller', trigger='interval', minutes=settings['interval'])
        else:
            scheduler.add_job(
                poll_all_clusters,
                'interval',
                minutes=settings['interval'],
                id='cluster_poller',
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )
        
        # 2. Update Vacuum
        job = scheduler.get_job('db_vacuum')
        from app.services.maintenance import run_vacuum_task
        if settings['enable_vacuum']:
            if not job:
                scheduler.add_job(run_vacuum_task, 'cron', day_of_week='sun', hour=0, minute=0, id='db_vacuum')
        else:
            if job:
                scheduler.remove_job('db_vacuum')

        # 3. Update Namespace CPU auto-collect
        nscpu_job = scheduler.get_job('namespace_cpu')
        if settings['namespace_cpu_auto_collect']:
            if not nscpu_job:
                from app.services.namespace_cpu import collect_namespace_cpu
                scheduler.add_job(
                    collect_namespace_cpu, "cron", minute=15, timezone="UTC",
                    id="namespace_cpu", replace_existing=True, coalesce=True, max_instances=1,
                )
        else:
            if nscpu_job:
                scheduler.remove_job('namespace_cpu')
                
    except Exception as e:
         logger.error(f"Failed to refresh jobs: {e}")
