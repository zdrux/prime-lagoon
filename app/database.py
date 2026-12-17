import os
from sqlalchemy import event
from sqlmodel import SQLModel, create_engine, Session, text

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///database_v13.db")

connect_args = {"check_same_thread": False, "timeout": 30}
engine = create_engine(DATABASE_URL, connect_args=connect_args)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_conn, _connection_record):
    try:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA busy_timeout=30000;")
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.close()
    except Exception:
        pass

def create_db_and_tables():
    # Enable WAL mode for better concurrency
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL;"))
        conn.commit()

    SQLModel.metadata.create_all(engine)
    
    # Migration: Add 'order' column to LicenseRule if missing
    try:
        with engine.connect() as conn:
            cluster_columns = {row[1] for row in conn.execute(text("PRAGMA table_info(cluster)"))}
            for name, definition in {
                "namespace_cpu_enabled": "BOOLEAN NOT NULL DEFAULT 0",
                "thanos_url": "TEXT",
                "namespace_cpu_since": "DATE",
                "redis_api_url": "TEXT",
                "redis_username": "TEXT",
                "redis_password": "TEXT",
            }.items():
                if name not in cluster_columns:
                    conn.execute(text(f"ALTER TABLE cluster ADD COLUMN {name} {definition}"))
            conn.commit()

            for table in ("namespacecpudaily", "namespacecpucollection"):
                columns = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
                if "eastern_day" not in columns:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN eastern_day BOOLEAN NOT NULL DEFAULT 0"))
                if table == "namespacecpudaily" and "cpu_request_quota_vcpu" not in columns:
                    conn.execute(text("ALTER TABLE namespacecpudaily ADD COLUMN cpu_request_quota_vcpu FLOAT"))
                if table == "namespacecpudaily" and "memory_json" not in columns:
                    conn.execute(text("ALTER TABLE namespacecpudaily ADD COLUMN memory_json TEXT"))
            conn.commit()

            # Check if column exists (SQLite specific)
            res = conn.execute(text("PRAGMA table_info(licenserule)"))
            columns = [row[1] for row in res.fetchall()]
            
            if columns and "order" not in columns:
                print("MIGRATION: Adding 'order' column to licenserule table...")
                conn.execute(text('ALTER TABLE licenserule ADD COLUMN "order" INTEGER DEFAULT 0'))
                conn.commit()
                print("MIGRATION: Success.")
            # Migration 2: Add analytics columns to clustersnapshot if missing
            res = conn.execute(text("PRAGMA table_info(clustersnapshot)"))
            columns = [row[1] for row in res.fetchall()]
            if columns:
                to_add = {
                    "project_count": 'INTEGER DEFAULT 0',
                    "machineset_count": 'INTEGER DEFAULT 0',
                    "machine_count": 'INTEGER DEFAULT 0',
                    "license_count": 'INTEGER DEFAULT 0',
                    "licensed_node_count": 'INTEGER DEFAULT 0'
                }
                for col, sql_type in to_add.items():
                    if col not in columns:
                        print(f"MIGRATION: Adding '{col}' column to clustersnapshot table...")
                        conn.execute(text(f'ALTER TABLE clustersnapshot ADD COLUMN "{col}" {sql_type}'))
                
                # New Migration for ServiceMesh/ArgoCD/Redis/Kafka
                new_cols = {
                    "service_mesh_json": "TEXT",
                    "argocd_json": "TEXT",
                    "redis_json": "TEXT",
                    "kafka_json": "TEXT"
                }
                for col, sql_type in new_cols.items():
                    if col not in columns:
                         print(f"MIGRATION: Adding '{col}' column to clustersnapshot table...")
                         conn.execute(text(f'ALTER TABLE clustersnapshot ADD COLUMN "{col}" {sql_type}'))

                conn.commit()
            
            # Migration 3: Add 'is_enabled' column to auditrule if missing
            res = conn.execute(text("PRAGMA table_info(auditrule)"))
            columns = [row[1] for row in res.fetchall()]
            if columns and "is_enabled" not in columns:
                print("MIGRATION: Adding 'is_enabled' column to auditrule table...")
                conn.execute(text('ALTER TABLE auditrule ADD COLUMN "is_enabled" BOOLEAN DEFAULT 1'))
                conn.commit()
                print("MIGRATION: Success.")
            
            # Migration 4: Add DASHBOARD_CACHE_TTL_MINUTES default if missing
            res = conn.execute(text("SELECT value FROM appconfig WHERE key = 'DASHBOARD_CACHE_TTL_MINUTES'"))
            if not res.fetchone():
                print("MIGRATION: Adding DASHBOARD_CACHE_TTL_MINUTES default...")
                conn.execute(text("INSERT INTO appconfig (key, value) VALUES ('DASHBOARD_CACHE_TTL_MINUTES', '15')"))
                conn.commit()

            # Migration 5: Add 'role' column to user and deprecated 'is_admin' handling
            res = conn.execute(text("PRAGMA table_info(user)"))
            columns = [row[1] for row in res.fetchall()]
            if columns and "role" not in columns:
                print("MIGRATION: Adding 'role' column to user table...")
                conn.execute(text('ALTER TABLE user ADD COLUMN "role" VARCHAR DEFAULT "user"'))
                
                # Backfill from is_admin if it exists
                if "is_admin" in columns:
                    print("MIGRATION: Backfilling roles from is_admin...")
                    conn.execute(text("UPDATE user SET role = 'admin' WHERE is_admin = 1"))
                    conn.execute(text("UPDATE user SET role = 'user' WHERE is_admin = 0"))
                
                conn.commit()
                print("MIGRATION: Success.")

            if columns and "display_name" not in columns:
                print("MIGRATION: Adding 'display_name' column to user table...")
                conn.execute(text('ALTER TABLE user ADD COLUMN "display_name" TEXT'))
                conn.commit()
                print("MIGRATION: Success.")

            # Covering index for latest successful snapshot lookup per cluster (global search & dashboard)
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_clustersnapshot_cluster_status_id "
                    "ON clustersnapshot (cluster_id, status, id)"
                )
            )
            conn.commit()

    except Exception as e:
        print(f"MIGRATION ERROR: {e}")

def get_session():
    with Session(engine) as session:
        yield session
