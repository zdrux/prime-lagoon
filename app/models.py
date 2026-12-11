from typing import Optional, Any
from datetime import date, datetime, timezone
from sqlmodel import Field, SQLModel, Column, Text, Boolean
from pydantic import field_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class ClusterBase(SQLModel):
    name: str = Field(index=True, unique=True)
    unique_id: Optional[str] = Field(default=None, index=True) # OpenShift Cluster ID
    api_url: str
    token: str
    datacenter: Optional[str] = Field(default="Azure")
    environment: Optional[str] = Field(default="DEV")
    tags: Optional[str] = None # JSON string of KV pairs
    namespace_cpu_enabled: bool = False
    thanos_url: Optional[str] = None
    redis_api_url: Optional[str] = None
    redis_username: Optional[str] = None
    redis_password: Optional[str] = None

class Cluster(ClusterBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    namespace_cpu_since: Optional[date] = None

class ClusterCreate(ClusterBase):
    tags: Optional[str] = None # JSON string

class ClusterRead(ClusterBase):
    id: int

    @field_validator('token')
    @classmethod
    def mask_token(cls, v: str) -> str:
        return "********"

    @field_validator('redis_password')
    @classmethod
    def mask_redis_password(cls, v: Optional[str]) -> Optional[str]:
        if v:
            return "********"
        return None

class ClusterUpdate(SQLModel):
    name: Optional[str] = None
    unique_id: Optional[str] = None
    api_url: Optional[str] = None
    token: Optional[str] = None
    datacenter: Optional[str] = None
    environment: Optional[str] = None
    tags: Optional[str] = None # JSON string of KV pairs
    namespace_cpu_enabled: Optional[bool] = None
    thanos_url: Optional[str] = None
    redis_api_url: Optional[str] = None
    redis_username: Optional[str] = None
    redis_password: Optional[str] = None


class NamespaceCPUCollection(SQLModel, table=True):
    cluster_id: int = Field(primary_key=True, foreign_key="cluster.id")
    day: date = Field(primary_key=True, index=True)
    eastern_day: bool = False
    status: str
    detail: Optional[str] = None


class NamespaceCPUDaily(SQLModel, table=True):
    cluster_id: int = Field(primary_key=True, foreign_key="cluster.id")
    day: date = Field(primary_key=True, index=True)
    eastern_day: bool = False
    namespace: str = Field(primary_key=True)
    cluster_name: str
    environment: Optional[str] = None
    usage_json: str
    quota_json: str
    cpu_request_quota_vcpu: float | None = None
    memory_json: str | None = None
    mapids_json: str
    ambiguous_quota: bool = False


class MapIdAppMapping(SQLModel, table=True):
    mapid: str = Field(primary_key=True)
    app_name: str
    lob: Optional[str] = None
    updated_at: datetime = Field(default_factory=utc_now)
    updated_by: Optional[str] = None

class AuditBundle(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    description: Optional[str] = None
    # Bundle defines scope for children
    match_datacenter: Optional[str] = None 
    match_environment: Optional[str] = None
    tags: Optional[str] = None # JSON string required tags

class AuditRule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    description: Optional[str] = None
    tags: Optional[str] = None # JSON string required tags (if ad-hoc)
    
    # Bundle Link
    bundle_id: Optional[int] = Field(default=None, foreign_key="auditbundle.id")
    
    # Target
    resource_kind: str
    api_version: str
    namespace: Optional[str] = None # If null, cluster scoped or all namespaces? Let's assume cluster scoped or we just fetch 'All'
    
    # Logic
    check_type: str = Field(default="VALIDATION") # "VALIDATION", "EXISTENCE", "FORBIDDANCE"
    field_path: Optional[str] = Field(default="") # spec.foo.bar
    operator: str # "equals", "exists", "contains" and their "not_" variants
    expected_value: Optional[str] = None
    match_resource_name: Optional[str] = None # New: Target specific resource by name
    
    # Advanced Logic
    condition_logic: str = Field(default="AND") # "AND" or "OR"
    extra_conditions: Optional[str] = None # JSON list of {field_path, operator, expected_value}
    
    # Scope
    match_datacenter: Optional[str] = None # "Azure", "HCI", or None for all
    match_environment: Optional[str] = None
    is_enabled: bool = Field(default=True)

class ComplianceScore(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    cluster_id: int = Field(index=True)
    timestamp: str 
    passed_count: int
    total_count: int
    score: float
    results_json: Optional[str] = None # Detailed list of AuditResult objects

class LicenseUsage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    cluster_id: int = Field(index=True)
    timestamp: str
    node_count: int
    total_vcpu: float
    license_count: int
    details_json: Optional[str] = None # Detailed breakdown for audit

class MapidLicenseUsage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    cluster_id: int = Field(index=True)
    timestamp: str = Field(index=True)
    mapid: str = Field(index=True)
    lob: Optional[str] = None
    node_count: int
    total_vcpu: float
    license_count: int


class LicenseRule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    rule_type: str = Field(default="name_match") # "name_match", "label_match"
    match_value: str # regex for name, or "key=value" for label
    action: str = Field(default="INCLUDE") # "INCLUDE", "EXCLUDE"
    order: int = Field(default=0)
    is_active: bool = Field(default=True)

class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    display_name: Optional[str] = Field(default=None)
    
    @field_validator('username', mode='before')
    @classmethod
    def normalize_username(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.lower().strip()
        return v
    role: str = Field(default="user") # "admin", "operator", "user"
    
    # Database column for is_admin (required by schema NOT NULL)
    # We map it to a private-ish field since we want to use the property for logic
    is_admin_db: bool = Field(default=False, sa_column=Column("is_admin", Boolean, nullable=False, default=False))
    
    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @is_admin.setter
    def is_admin(self, value: bool):
        if value:
            self.role = "admin"
            self.is_admin_db = True
        elif self.role == "admin": 
            # If turning off admin, default to user? 
            # Or should we just leave it alone? 
            # Logic in settings.py sets role first, then tries to sync is_admin.
            # If we set is_admin=False, we should probably set role="user" if it was "admin"
            self.role = "user"
            self.is_admin_db = False
        else:
            self.is_admin_db = False
        
    @property
    def is_operator(self) -> bool:
        return self.role in ["admin", "operator"]

class AppConfig(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: Optional[str] = None

class ClusterSnapshot(SQLModel, table=True):
    __tablename__ = "clustersnapshot"
    
    id: Optional[int] = Field(default=None, primary_key=True)
    cluster_id: int = Field(foreign_key="cluster.id", index=True)
    timestamp: datetime = Field(default_factory=utc_now, index=True)
    status: str = Field(default="Success") # Success, Partial, Failed
    
    # Identity freeze
    captured_name: Optional[str] = None
    captured_unique_id: Optional[str] = None
    
    # Store key metrics for quick lookup/graphs
    node_count: int = Field(default=0)
    vcpu_count: float = Field(default=0.0)
    project_count: int = Field(default=0)
    machineset_count: int = Field(default=0)
    machine_count: int = Field(default=0)
    license_count: int = Field(default=0)
    licensed_node_count: int = Field(default=0)
    
    # Store full data dump
    data_json: str = Field(sa_column=Column(Text)) # Stores compressed/large JSON blob
    service_mesh_json: Optional[str] = Field(default=None, sa_column=Column(Text)) # Stores detected mesh details
    argocd_json: Optional[str] = Field(default=None, sa_column=Column(Text)) # Stores detected argocd details
    redis_json: Optional[str] = Field(default=None, sa_column=Column(Text)) # Stores detected Redis Enterprise details
    kafka_json: Optional[str] = Field(default=None, sa_column=Column(Text)) # Stores detected Kafka (Strimzi) details

class NamespaceExclusionRule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    match_pattern: str # Regex or glob pattern
    is_active: bool = Field(default=True)
    description: Optional[str] = None


class ReportTemplate(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    description: Optional[str] = None
    report_type: str = Field(default="rbac_access_membership", index=True)
    config_json: str = Field(sa_column=Column(Text))
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    is_active: bool = Field(default=True)


class ReportRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    template_id: Optional[int] = Field(default=None, foreign_key="reporttemplate.id", index=True)
    template_name: str
    report_type: str = Field(default="rbac_access_membership", index=True)
    config_json: str = Field(sa_column=Column(Text))
    cluster_ids_json: str = Field(sa_column=Column(Text))
    requested_by: str
    status: str = Field(default="QUEUED", index=True)
    created_at: datetime = Field(default_factory=utc_now, index=True)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    expires_at: Optional[datetime] = Field(default=None, index=True)
    summary_json: Optional[str] = Field(default=None, sa_column=Column(Text))


class ReportRunCluster(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="reportrun.id", index=True)
    cluster_id: int = Field(index=True)
    cluster_name: str
    status: str = Field(default="QUEUED", index=True)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    row_count: int = Field(default=0)
    error: Optional[str] = None
    results_json: Optional[str] = Field(default=None, sa_column=Column(Text))

