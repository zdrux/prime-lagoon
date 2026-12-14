// Synthetic dataset modeled directly after OCP Inventory's real domain & screenshot
window.MOCK_DATA = {
  user: {
    username: 'druciare',
    role: 'Administrator',
    initials: 'D'
  },
  snapshots: [
    { id: '', label: 'Live Mode (Real-time)', timestamp: '11/10/2026, 04:40:55 PM EST', isLive: true },
    { id: 'snap-2026-11-09', label: 'Snapshot — Nov 9, 2026 02:00 AM', timestamp: '11/09/2026, 02:00:00 AM EST', isLive: false },
    { id: 'snap-2026-11-02', label: 'Snapshot — Nov 2, 2026 02:00 AM', timestamp: '11/02/2026, 02:00:00 AM EST', isLive: false },
    { id: 'snap-2026-10-26', label: 'Snapshot — Oct 26, 2026 02:00 AM', timestamp: '10/26/2026, 02:00:00 AM EST', isLive: false }
  ],
  clusters: [
    { id: 1, name: 'APIFA DEV Central', dc: 'AZURE', env: 'DEV', version: '4.20.32', nodes: 12, licNodes: 3, licenses: 6, vcpus: 120, licVcpus: 24, status: 'healthy', sm: true, cd: false, console: 'https://console-openshift-console.apps.apifa-dev.example.com' },
    { id: 2, name: 'APIFB DEV Central', dc: 'AZURE', env: 'DEV', version: '4.20.32', nodes: 11, licNodes: 1, licenses: 2, vcpus: 120, licVcpus: 8, status: 'healthy', sm: false, cd: true, console: 'https://console-openshift-console.apps.apifb-dev.example.com' },
    { id: 3, name: 'CBX ARO DEV Central', dc: 'AZURE', env: 'DEV', version: '4.20.32', nodes: 18, licNodes: 0, licenses: 0, vcpus: 156, licVcpus: 0, status: 'healthy', sm: false, cd: false, console: 'https://console-openshift-console.apps.cbx-dev.example.com' },
    { id: 4, name: 'CMSP DEV Central', dc: 'AZURE', env: 'DEV', version: '4.20.32', nodes: 69, licNodes: 47, licenses: 216, vcpus: 1824, licVcpus: 864, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmsp-dev-c.example.com' },
    { id: 5, name: 'CMSP DEV East', dc: 'AZURE', env: 'DEV', version: '4.20.32', nodes: 44, licNodes: 31, licenses: 118, vcpus: 632, licVcpus: 472, status: 'healthy', sm: true, cd: false, console: 'https://console-openshift-console.apps.cmsp-dev-e.example.com' },
    { id: 6, name: 'CMSP PROD Central', dc: 'AZURE', env: 'PROD', version: '4.18.28', nodes: 55, licNodes: 42, licenses: 168, vcpus: 840, licVcpus: 672, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmsp-prod-c.example.com' },
    { id: 7, name: 'CMSP PROD East', dc: 'AZURE', env: 'PROD', version: '4.18.28', nodes: 55, licNodes: 42, licenses: 168, vcpus: 832, licVcpus: 672, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmsp-prod-e.example.com' },
    { id: 8, name: 'CMSP UAT Central', dc: 'AZURE', env: 'UAT', version: '4.20.32', nodes: 75, licNodes: 61, licenses: 244, vcpus: 1160, licVcpus: 976, status: 'upgrading', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmsp-uat-c.example.com' },
    { id: 9, name: 'CMSP UAT East', dc: 'AZURE', env: 'UAT', version: '4.20.32', nodes: 73, licNodes: 59, licenses: 235, vcpus: 1120, licVcpus: 944, status: 'healthy', sm: true, cd: false, console: 'https://console-openshift-console.apps.cmsp-uat-e.example.com' },
    { id: 10, name: 'CMT DEV Central', dc: 'AZURE', env: 'DEV', version: '4.18.28', nodes: 73, licNodes: 58, licenses: 232, vcpus: 1108, licVcpus: 928, status: 'healthy', sm: false, cd: true, console: 'https://console-openshift-console.apps.cmt-dev-c.example.com' },
    { id: 11, name: 'CMT DEV East', dc: 'AZURE', env: 'DEV', version: '4.18.28', nodes: 65, licNodes: 52, licenses: 208, vcpus: 992, licVcpus: 832, status: 'healthy', sm: false, cd: true, console: 'https://console-openshift-console.apps.cmt-dev-e.example.com' },
    { id: 12, name: 'CMT PROD Central', dc: 'AZURE', env: 'PROD', version: '4.18.28', nodes: 52, licNodes: 37, licenses: 148, vcpus: 784, licVcpus: 592, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmt-prod-c.example.com' },
    { id: 13, name: 'CMT PROD East', dc: 'AZURE', env: 'PROD', version: '4.18.28', nodes: 55, licNodes: 40, licenses: 148, vcpus: 784, licVcpus: 592, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.cmt-prod-e.example.com' },
    { id: 14, name: 'CORE HCI PROD West', dc: 'HCI', env: 'PROD', version: '4.18.28', nodes: 84, licNodes: 68, licenses: 272, vcpus: 2688, licVcpus: 2176, status: 'healthy', sm: true, cd: true, console: 'https://console-openshift-console.apps.core-hci-prod.example.com' },
    { id: 15, name: 'CORE HCI UAT West', dc: 'HCI', env: 'UAT', version: '4.20.32', nodes: 42, licNodes: 30, licenses: 120, vcpus: 1344, licVcpus: 960, status: 'healthy', sm: false, cd: true, console: 'https://console-openshift-console.apps.core-hci-uat.example.com' },
    { id: 16, name: 'PAYMENTS HCI PROD', dc: 'HCI', env: 'PROD', version: '4.18.28', nodes: 64, licNodes: 54, licenses: 216, vcpus: 2048, licVcpus: 1728, status: 'degraded', sm: true, cd: true, console: 'https://console-openshift-console.apps.pay-hci-prod.example.com' }
  ],
  mapids: [
    { mapid: 'MAP-4021', app: 'Core Payments Engine', env: 'PROD', clusters: 4, nodes: 142, vcpus: 2272, licenses: 568, delta: +12 },
    { mapid: 'MAP-1180', app: 'Customer Identity Hub', env: 'PROD', clusters: 6, nodes: 118, vcpus: 1888, licenses: 472, delta: 0 },
    { mapid: 'MAP-7734', app: 'Digital Channels API', env: 'UAT', clusters: 5, nodes: 94, vcpus: 1504, licenses: 376, delta: +8 },
    { mapid: 'MAP-2095', app: 'Risk & Fraud Scoring', env: 'PROD', clusters: 3, nodes: 86, vcpus: 1376, licenses: 344, delta: -4 },
    { mapid: 'MAP-5512', app: 'Treasury Settlement', env: 'DEV', clusters: 4, nodes: 64, vcpus: 1024, licenses: 256, delta: +16 },
    { mapid: 'UNMAPPED', app: 'Unlabeled Workloads (14 namespaces)', env: 'DEV', clusters: 3, nodes: 22, vcpus: 352, licenses: 88, delta: +6 }
  ],
  storage: [
    { cluster: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', ns: 'payments-core', mapid: 'MAP-4021', pvc: 'pg-primary-data-0', pv: 'pvc-9a81f2', gb: 500, mode: 'RWO', sc: 'managed-csi-premium', phase: 'Bound', azureFiles: false },
    { cluster: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', ns: 'payments-core', mapid: 'MAP-4021', pvc: 'shared-ledger-exports', pv: 'pvc-4b22c1', gb: 250, mode: 'RWX', sc: 'azurefile-csi-premium', phase: 'Bound', azureFiles: true },
    { cluster: 'CMSP PROD East', env: 'PROD', dc: 'AZURE', ns: 'identity-sso', mapid: 'MAP-1180', pvc: 'keycloak-audit-vol', pv: 'pvc-7c10e8', gb: 120, mode: 'RWX', sc: 'azurefile-csi', phase: 'Bound', azureFiles: true },
    { cluster: 'CORE HCI PROD West', env: 'PROD', dc: 'HCI', ns: 'risk-engine', mapid: 'MAP-2095', pvc: 'kafka-broker-0', pv: 'pvc-1f99a3', gb: 1024, mode: 'RWO', sc: 'ocs-storagecluster-ceph-rbd', phase: 'Bound', azureFiles: false },
    { cluster: 'CMSP UAT Central', env: 'UAT', dc: 'AZURE', ns: 'channels-api', mapid: 'MAP-7734', pvc: 'redis-cache-data', pv: 'pvc-3d84b7', gb: 64, mode: 'RWO', sc: 'managed-csi', phase: 'Bound', azureFiles: false },
    { cluster: 'APIFA DEV Central', env: 'DEV', dc: 'AZURE', ns: 'apifa-sandbox', mapid: 'MAP-5512', pvc: 'dev-artifacts-share', pv: 'pvc-8e41d9', gb: 100, mode: 'RWX', sc: 'azurefile-csi', phase: 'Pending', azureFiles: true }
  ],
  operators: [
    { name: 'openshift-gitops-operator', consensus: '1.14.2', versions: { 'CMSP PROD Central': '1.14.2', 'CMSP PROD East': '1.14.2', 'CMSP UAT Central': '1.15.0', 'CORE HCI PROD West': '1.14.2', 'APIFA DEV Central': null } },
    { name: 'servicemeshoperator', consensus: '2.6.4', versions: { 'CMSP PROD Central': '2.6.4', 'CMSP PROD East': '2.6.4', 'CMSP UAT Central': '2.6.4', 'CORE HCI PROD West': '2.5.9', 'APIFA DEV Central': '2.6.4' } },
    { name: 'cluster-logging', consensus: '5.9.6', versions: { 'CMSP PROD Central': '5.9.6', 'CMSP PROD East': '5.9.6', 'CMSP UAT Central': '5.9.6', 'CORE HCI PROD West': '5.9.6', 'APIFA DEV Central': '5.9.6' } },
    { name: 'cert-manager-operator', consensus: '1.15.1', versions: { 'CMSP PROD Central': '1.15.1', 'CMSP PROD East': '1.15.1', 'CMSP UAT Central': '1.15.1', 'CORE HCI PROD West': '1.14.0', 'APIFA DEV Central': '1.15.1' } },
    { name: 'compliance-operator', consensus: '1.6.1', versions: { 'CMSP PROD Central': '1.6.1', 'CMSP PROD East': '1.6.1', 'CMSP UAT Central': '1.6.1', 'CORE HCI PROD West': '1.6.1', 'APIFA DEV Central': null } }
  ],
  complianceRules: [
    { id: 'CIS-1.2', name: 'Cluster-Admin Binding Restriction', bundle: 'RBAC Security', severity: 'High', clusters: 16, passRate: 94 },
    { id: 'OCP-4.1', name: 'TLS 1.2+ Minimum Ingress Profile', bundle: 'Network Hardening', severity: 'High', clusters: 16, passRate: 100 },
    { id: 'LIC-2.0', name: 'Mandatory MAPID Namespace Label', bundle: 'FinOps & Licensing', severity: 'Medium', clusters: 16, passRate: 81 },
    { id: 'STR-3.4', name: 'Encrypted StorageClass Default', bundle: 'Storage Policy', severity: 'Medium', clusters: 16, passRate: 88 }
  ],
  users: [
    { username: 'druciare', role: 'Admin', auth: 'LDAP', lastSeen: 'Active now' },
    { username: 'mchen-ops', role: 'Operator', auth: 'LDAP', lastSeen: '12 mins ago' },
    { username: 'jpatel-sre', role: 'Operator', auth: 'LDAP', lastSeen: '2 hours ago' },
    { username: 'finops-viewer', role: 'User', auth: 'Local', lastSeen: 'Yesterday' }
  ],
  reports: [
    {
      id: 'rbac-admin-audit',
      name: 'RBAC Cluster-Admin Access Audit',
      engine: 'rbac',
      engineLabel: 'RBAC (K8s API)',
      builtIn: true,
      description: 'Joins RoleBindings, ClusterRoleBindings, and OpenShift Groups to flag users missing SSID naming standards.',
      lastRun: '11/10/2026, 02:15 PM',
      lastStatus: 'Completed (16 clusters)',
      config: { clusterRoles: 'cluster-admin, admin', condition: 'not_contains "ssid"', exclusions: 'system:serviceaccount:*' },
      columns: ['Cluster', 'Scope', 'Binding', 'ClusterRole', 'Subject', 'Nonmatching Users', 'Finding'],
      rows: [
        ['CMSP PROD Central', 'Cluster', 'cluster-admins-ops', 'cluster-admin', 'Group: ocp-sre-admins', 'jpatel-sre', 'REVIEW'],
        ['CMSP PROD East', 'Namespace: payments-core', 'payments-admin', 'admin', 'Group: pay-leads', '—', 'CLEAR'],
        ['CORE HCI PROD West', 'Cluster', 'legacy-admin-bind', 'cluster-admin', 'User: svc-deploy', 'svc-deploy', 'FLAGGED'],
        ['CMSP UAT Central', 'Namespace: channels-api', 'channels-editors', 'edit', 'Group: uat-devs', '—', 'CLEAR']
      ]
    },
    {
      id: 'namespace-cpu-hourly',
      name: 'Namespace Average vCPU & Memory by Hour',
      engine: 'thanos',
      engineLabel: 'Thanos / PromQL',
      builtIn: true,
      description: 'Hourly container CPU usage, limits/requests quotas, and memory working set rolled up per namespace and MAPID.',
      lastRun: '11/10/2026, 04:00 AM',
      lastStatus: 'Completed (14 clusters)',
      config: { queryMode: 'range', promql: 'avg_over_time((sum by (namespace) (rate(container_cpu_usage_seconds_total{container!="",namespace!~"openshift-.*"}[5m])))[1h:5m])', window: '24h (1h step)', unit: 'vCPU' },
      columns: ['Cluster', 'Env', 'Namespace', 'MAPID', 'Avg vCPU', 'Peak vCPU', 'CPU Limit Quota', 'Mem Working Set'],
      rows: [
        ['CMSP PROD Central', 'PROD', 'payments-core', 'MAP-4021', '18.42', '26.10', '40.00', '94.2 GiB'],
        ['CMSP PROD East', 'PROD', 'identity-sso', 'MAP-1180', '11.85', '15.40', '24.00', '52.8 GiB'],
        ['CORE HCI PROD West', 'PROD', 'risk-engine', 'MAP-2095', '24.10', '31.75', '48.00', '128.4 GiB'],
        ['CMSP UAT Central', 'UAT', 'channels-api', 'MAP-7734', '6.30', '9.80', '16.00', '28.1 GiB']
      ]
    },
    {
      id: 'pods-missing-limits',
      name: 'Pods Missing CPU / Memory Limits',
      engine: 'k8s',
      engineLabel: 'K8s API Query',
      builtIn: false,
      description: 'Scans running Pods across non-system namespaces for containers without defined resource limits.',
      lastRun: '11/09/2026, 11:30 AM',
      lastStatus: 'Completed (16 clusters)',
      config: { apiVersion: 'v1', kind: 'Pod', filter: 'spec.containers[*].resources.limits is_empty', nsExclude: 'openshift-*, kube-*' },
      columns: ['Cluster', 'Namespace', 'Pod Name', 'Container', 'CPU Limit', 'Memory Limit'],
      rows: [
        ['APIFA DEV Central', 'apifa-sandbox', 'mock-gateway-7d8f9', 'envoy-proxy', 'None', 'None'],
        ['CMSP DEV Central', 'dev-analytics', 'spark-driver-0', 'driver', 'None', '8Gi'],
        ['CMT DEV East', 'cmt-batch', 'nightly-loader-4k2p', 'worker', '2000m', 'None']
      ]
    },
    {
      id: 'oomkilled-7d',
      name: 'Top OOMKilled Containers (7d)',
      engine: 'thanos',
      engineLabel: 'Thanos / PromQL',
      builtIn: false,
      description: 'Identifies workloads repeatedly terminated for Out-Of-Memory over the last 7 days via kube_pod_container_status_last_terminated_reason.',
      lastRun: '11/10/2026, 09:05 AM',
      lastStatus: 'Completed (16 clusters)',
      config: { queryMode: 'instant', promql: 'sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total{reason="OOMKilled"}[7d])) > 0', window: '7d', unit: 'Events' },
      columns: ['Cluster', 'Env', 'Namespace', 'Pod', 'OOMKills (7d)', 'Memory Limit'],
      rows: [
        ['CMSP UAT Central', 'UAT', 'channels-api', 'bff-aggregator-6c9f', '14', '2 GiB'],
        ['PAYMENTS HCI PROD', 'PROD', 'settlement-batch', 'recon-worker-2', '6', '4 GiB'],
        ['CMT DEV Central', 'DEV', 'reporting-jobs', 'pdf-exporter-8b1d', '19', '1 GiB']
      ]
    }
  ],
  recentReportRuns: [
    { id: 'run-412', reportName: 'Namespace Average vCPU & Memory by Hour', engineLabel: 'Thanos / PromQL', user: 'scheduler', time: '11/10/2026, 04:00 AM', clusters: '14 / 14', status: 'Completed' },
    { id: 'run-411', reportName: 'RBAC Cluster-Admin Access Audit', engineLabel: 'RBAC (K8s API)', user: 'druciare', time: '11/10/2026, 02:15 PM', clusters: '16 / 16', status: 'Completed' },
    { id: 'run-410', reportName: 'Top OOMKilled Containers (7d)', engineLabel: 'Thanos / PromQL', user: 'mchen-ops', time: '11/10/2026, 09:05 AM', clusters: '16 / 16', status: 'Completed' },
    { id: 'run-409', reportName: 'Pods Missing CPU / Memory Limits', engineLabel: 'K8s API Query', user: 'druciare', time: '11/09/2026, 11:30 AM', clusters: '16 / 16', status: 'Completed' }
  ],
  searchIndex: {
    projects: [
      { name: 'payments-core', clusterId: 6, clusterName: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'payments-ledger', clusterId: 6, clusterName: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'settlement-batch', clusterId: 16, clusterName: 'PAYMENTS HCI PROD', env: 'PROD', dc: 'HCI', mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'identity-sso', clusterId: 7, clusterName: 'CMSP PROD East', env: 'PROD', dc: 'AZURE', mapid: 'MAP-1180', app: 'Customer Identity Hub' },
      { name: 'identity-federation', clusterId: 6, clusterName: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', mapid: 'MAP-1180', app: 'Customer Identity Hub' },
      { name: 'channels-api', clusterId: 8, clusterName: 'CMSP UAT Central', env: 'UAT', dc: 'AZURE', mapid: 'MAP-7734', app: 'Digital Channels API' },
      { name: 'risk-engine', clusterId: 14, clusterName: 'CORE HCI PROD West', env: 'PROD', dc: 'HCI', mapid: 'MAP-2095', app: 'Risk & Fraud Scoring' },
      { name: 'apifa-sandbox', clusterId: 1, clusterName: 'APIFA DEV Central', env: 'DEV', dc: 'AZURE', mapid: 'MAP-5512', app: 'Treasury Settlement' }
    ],
    nodes: [
      { name: 'cmsp-prod-c-worker-pay-0', clusterId: 6, clusterName: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', vcpu: 32, licenses: 8, mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'cmsp-prod-c-worker-pay-1', clusterId: 6, clusterName: 'CMSP PROD Central', env: 'PROD', dc: 'AZURE', vcpu: 32, licenses: 8, mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'pay-hci-prod-worker-0', clusterId: 16, clusterName: 'PAYMENTS HCI PROD', env: 'PROD', dc: 'HCI', vcpu: 64, licenses: 16, mapid: 'MAP-4021', app: 'Core Payments Engine' },
      { name: 'cmsp-prod-e-worker-sso-0', clusterId: 7, clusterName: 'CMSP PROD East', env: 'PROD', dc: 'AZURE', vcpu: 16, licenses: 4, mapid: 'MAP-1180', app: 'Customer Identity Hub' },
      { name: 'cmsp-uat-c-worker-0', clusterId: 8, clusterName: 'CMSP UAT Central', env: 'UAT', dc: 'AZURE', vcpu: 16, licenses: 4, mapid: 'MAP-7734', app: 'Digital Channels API' },
      { name: 'core-hci-prod-worker-risk-0', clusterId: 14, clusterName: 'CORE HCI PROD West', env: 'PROD', dc: 'HCI', vcpu: 32, licenses: 8, mapid: 'MAP-2095', app: 'Risk & Fraud Scoring' }
    ]
  }
};
