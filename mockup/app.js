// OCP Inventory — Interactive Redesign Mockup Controller

const state = {
  route: 'dashboard',
  subTab: null,
  selectedClusterId: 6,
  snapshotId: '',
  isAdmin: true,
  search: '',
  envFilters: new Set(),
  dcFilters: new Set(),
  azureFilesOnly: false,
  sortCol: 'name',
  sortDir: 'asc',
  chartInstances: []
};

function toggleMockRole() {
  state.isAdmin = !state.isAdmin;
  const roleEl = document.getElementById('mock-role-label');
  if (roleEl) roleEl.innerHTML = `<span class="status-dot"></span> ${state.isAdmin ? 'Administrator' : 'Operator'}`;
  const settingsNav = document.querySelector('[data-nav="settings"]');
  if (settingsNav) settingsNav.style.display = state.isAdmin ? '' : 'none';
  if (!state.isAdmin && state.route === 'settings') {
    navigate('dashboard');
    return;
  }
  showToast(`Switched mockup preview to ${state.isAdmin ? 'Administrator' : 'Operator'} view`);
  render();
}

function clearCharts() {
  state.chartInstances.forEach(c => { try { c.destroy(); } catch (_) {} });
  state.chartInstances = [];
}

function snapshotMultiplier() {
  if (!state.snapshotId) return 1;
  if (state.snapshotId === 'snap-2026-11-09') return 0.98;
  if (state.snapshotId === 'snap-2026-11-02') return 0.94;
  return 0.90;
}

function getActiveSnapshot() {
  return window.MOCK_DATA.snapshots.find(s => s.id === state.snapshotId) || window.MOCK_DATA.snapshots[0];
}

function getClusters() {
  const m = snapshotMultiplier();
  return window.MOCK_DATA.clusters.map(c => ({
    ...c,
    nodes: Math.max(3, Math.round(c.nodes * m)),
    licNodes: Math.round(c.licNodes * m),
    licenses: Math.round(c.licenses * m),
    vcpus: Math.round(c.vcpus * m),
    licVcpus: Math.round(c.licVcpus * m)
  }));
}

function envBadge(env) {
  const cls = env === 'PROD' ? 'badge-prod' : env === 'UAT' ? 'badge-uat' : 'badge-dev';
  return `<span class="badge ${cls}">${env}</span>`;
}

function statusDot(status) {
  const color = status === 'healthy' ? 'var(--success)' : status === 'upgrading' ? 'var(--accent)' : 'var(--danger)';
  const label = status === 'healthy' ? 'Healthy' : status === 'upgrading' ? 'Upgrading' : 'Degraded';
  return `<span title="${label}" style="width:8px;height:8px;border-radius:50%;background:${color};display:inline-block;flex-shrink:0;"></span>`;
}

// =========================================================================
// Navigation & Shell Controls
// =========================================================================
function navigate(route, subTab = null) {
  state.route = route;
  state.subTab = subTab;
  state.search = '';
  state.envFilters.clear();
  state.dcFilters.clear();
  state.azureFilesOnly = false;
  if (route === 'reports' && typeof reportState !== 'undefined') {
    reportState.activeReportId = null;
  }

  document.querySelectorAll('.nav-item').forEach(el => {
    el.classList.toggle('active', el.dataset.nav === route);
  });

  render();
}

function openCluster(clusterId, tab = 'nodes') {
  state.selectedClusterId = clusterId;
  navigate('cluster', tab);
}

function toggleSidebar() {
  const sb = document.getElementById('sidebar');
  const icon = document.getElementById('sidebar-collapse-icon');
  sb.classList.toggle('collapsed');
  icon.className = sb.classList.contains('collapsed') ? 'fas fa-angles-right' : 'fas fa-angles-left';
}

function setBreadcrumbs(parts) {
  const el = document.getElementById('breadcrumbs');
  el.innerHTML = parts.map((p, idx) => {
    const isLast = idx === parts.length - 1;
    const sep = idx > 0 ? `<span class="crumb-sep">/</span>` : '';
    if (isLast) return `${sep}<span class="crumb-current">${p.label}</span>`;
    if (p.onClick) return `${sep}<a onclick="${p.onClick}">${p.label}</a>`;
    return `${sep}<span>${p.label}</span>`;
  }).join('');
}

function onSnapshotChange(val) {
  state.snapshotId = val;
  const snap = getActiveSnapshot();
  const ctrl = document.getElementById('snapshot-control');
  const dot = document.getElementById('snapshot-dot');
  const banner = document.getElementById('time-travel-banner');

  if (snap.isLive) {
    ctrl.classList.remove('historical');
    dot.style.background = 'var(--success)';
    banner.classList.remove('visible');
  } else {
    ctrl.classList.add('historical');
    dot.style.background = 'var(--warning)';
    document.getElementById('time-travel-label').textContent = snap.timestamp;
    banner.classList.add('visible');
  }
  render();
}

function returnToLive() {
  document.getElementById('snapshot-select').value = '';
  onSnapshotChange('');
  showToast('Returned to Live Mode');
}

// =========================================================================
// Main Render Router
// =========================================================================
function render() {
  clearCharts();
  switch (state.route) {
    case 'dashboard':  renderDashboard(); break;
    case 'cluster':    renderClusterWorkspace(); break;
    case 'operators':  renderOperators(); break;
    case 'license':    renderLicenseAnalytics(); break;
    case 'storage':    renderStorageAnalytics(); break;
    case 'compliance': renderCompliance(); break;
    case 'reports':    renderReports(); break;
    case 'config':     renderClusterConfig(); break;
    case 'settings':   renderAppSettings(); break;
    default:           renderDashboard();
  }
}

// =========================================================================
// 1. ALL CLUSTERS (Dashboard)
// =========================================================================
function getFilteredClusters() {
  const q = state.search.trim().toLowerCase();
  let rows = getClusters().filter(c => {
    if (q && !c.name.toLowerCase().includes(q) && !c.version.includes(q)) return false;
    if (state.envFilters.size && !state.envFilters.has(c.env)) return false;
    if (state.dcFilters.size && !state.dcFilters.has(c.dc)) return false;
    return true;
  });

  rows.sort((a, b) => {
    const av = a[state.sortCol], bv = b[state.sortCol];
    const cmp = typeof av === 'string' ? av.localeCompare(bv) : av - bv;
    return state.sortDir === 'asc' ? cmp : -cmp;
  });
  return rows;
}

function toggleFilter(type, val) {
  const set = type === 'env' ? state.envFilters : state.dcFilters;
  if (set.has(val)) set.delete(val); else set.add(val);
  renderDashboardTableOnly();
}

function sortBy(col) {
  if (state.sortCol === col) {
    state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
  } else {
    state.sortCol = col;
    state.sortDir = 'asc';
  }
  renderDashboardTableOnly();
}

function renderDashboard() {
  setBreadcrumbs([{ label: 'Fleet' }, { label: 'All Clusters' }]);
  const snap = getActiveSnapshot();
  const all = getClusters();

  const totalClusters = all.length;
  const totalNodes = all.reduce((s, c) => s + c.nodes, 0);
  const totalLicNodes = all.reduce((s, c) => s + c.licNodes, 0);
  const totalVcpus = all.reduce((s, c) => s + c.vcpus, 0);
  const totalLicVcpus = all.reduce((s, c) => s + c.licVcpus, 0);
  const totalLicenses = all.reduce((s, c) => s + c.licenses, 0);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Cluster Inventory</h1>
        <p class="page-subtitle">
          Fleet-wide OpenShift capacity &amp; Red Hat licensing &bull; Data as of
          <strong style="color:var(--text-primary);">${snap.timestamp}</strong>
        </p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="showToast('Exported Cluster_Inventory.xlsx')">
          <i class="fas fa-file-excel"></i> Excel
        </button>
        <button class="btn btn-secondary" onclick="showToast('Exported Cluster_Inventory.csv')">
          <i class="fas fa-file-csv"></i> CSV
        </button>
        <button class="btn btn-secondary" onclick="openTrendsModal()">
          <i class="fas fa-chart-line"></i> View Trends
        </button>
        ${state.isAdmin ? `<button class="btn btn-primary" onclick="navigate('config', 'clusters')"><i class="fas fa-plus"></i> Add Cluster</button>` : ''}
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card" style="--kpi-accent: var(--accent);">
        <div class="kpi-label">Total Clusters <i class="fas fa-server" style="color:var(--accent);"></i></div>
        <div class="kpi-value-row">
          <span class="kpi-value tabular">${totalClusters}</span>
          <span class="kpi-sub">14 Healthy &bull; 1 Upgrading &bull; 1 Degraded</span>
        </div>
      </div>
      <div class="kpi-card" style="--kpi-accent: var(--success);">
        <div class="kpi-label">Total Nodes <i class="fas fa-microchip" style="color:var(--success);"></i></div>
        <div class="kpi-value-row">
          <span class="kpi-value tabular">${totalNodes.toLocaleString()}</span>
          <span class="kpi-sub tabular">${totalLicNodes.toLocaleString()} licensed</span>
        </div>
      </div>
      <div class="kpi-card" style="--kpi-accent: var(--violet);">
        <div class="kpi-label">Total vCPUs <i class="fas fa-gauge-high" style="color:var(--violet);"></i></div>
        <div class="kpi-value-row">
          <span class="kpi-value tabular">${totalVcpus.toLocaleString()}</span>
          <span class="kpi-sub tabular">${totalLicVcpus.toLocaleString()} licensed</span>
        </div>
      </div>
      <div class="kpi-card" style="--kpi-accent: var(--accent);">
        <div class="kpi-label">Total Licenses <i class="fas fa-id-badge" style="color:var(--accent);"></i></div>
        <div class="kpi-value-row">
          <span class="kpi-value tabular" style="color:var(--accent);">${totalLicenses.toLocaleString()}</span>
          <span class="kpi-sub">Red Hat OCP subs</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <div class="toolbar-group">
          <div class="search-box">
            <i class="fas fa-magnifying-glass"></i>
            <input type="text" id="dash-search" placeholder="Filter clusters by name or version..."
              value="${state.search}" oninput="state.search=this.value; renderDashboardTableOnly();" />
          </div>
          <div class="filter-group" id="env-filter-group">
            ${['DEV', 'UAT', 'PROD'].map(e => `
              <button class="filter-pill ${state.envFilters.has(e) ? 'active' : ''}"
                onclick="toggleFilter('env', '${e}')">${e}</button>
            `).join('')}
          </div>
          <div class="filter-group" id="dc-filter-group">
            ${['AZURE', 'HCI'].map(d => `
              <button class="filter-pill ${state.dcFilters.has(d) ? 'active' : ''}"
                onclick="toggleFilter('dc', '${d}')">${d}</button>
            `).join('')}
          </div>
        </div>
        <div class="toolbar-group">
          <span id="dash-count" style="font-size:12.5px; color:var(--text-muted);"></span>
        </div>
      </div>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th class="sortable" onclick="sortBy('name')">Cluster Name <i class="fas fa-sort" style="opacity:0.4;"></i></th>
              <th class="sortable" onclick="sortBy('nodes')">Total Nodes</th>
              <th class="sortable" onclick="sortBy('licNodes')">Licensed Nodes</th>
              <th class="sortable" onclick="sortBy('licenses')">Licenses</th>
              <th class="sortable" onclick="sortBy('vcpus')">Total vCPUs</th>
              <th class="sortable" onclick="sortBy('licVcpus')">Total Licensed vCPUs</th>
              <th>Console</th>
              <th>Datacenter</th>
              <th>Environment</th>
              <th class="sortable" onclick="sortBy('version')">Version</th>
              <th style="text-align:right;">Details</th>
            </tr>
          </thead>
          <tbody id="dash-tbody"></tbody>
        </table>
      </div>
    </div>
  `;

  renderDashboardTableOnly();
}

function renderDashboardTableOnly() {
  const rows = getFilteredClusters();
  const tbody = document.getElementById('dash-tbody');
  if (!tbody) return;

  // Sync filter pill active states
  document.querySelectorAll('#env-filter-group .filter-pill').forEach(btn => {
    btn.classList.toggle('active', state.envFilters.has(btn.textContent.trim()));
  });
  document.querySelectorAll('#dc-filter-group .filter-pill').forEach(btn => {
    btn.classList.toggle('active', state.dcFilters.has(btn.textContent.trim()));
  });

  document.getElementById('dash-count').textContent = `Showing ${rows.length} of ${window.MOCK_DATA.clusters.length} clusters`;

  tbody.innerHTML = rows.map(c => {
    const slug = c.name.toLowerCase().replace(/\s+/g, '');
    const apiUrl = `https://api.${slug}.example.com:6443`;
    return `
    <tr>
      <td>
        <div class="cluster-cell">
          ${statusDot(c.status)}
          <button class="cluster-name-btn" onclick="openCluster(${c.id})" title="Open ${c.name} resources (Nodes, Machines, Projects, Storage)">${c.name}</button>
          <span class="cluster-tags">
            <span class="mini-tag sm ${c.sm ? '' : 'placeholder'}" title="Service Mesh Installed">SM</span>
            <span class="mini-tag cd ${c.cd ? '' : 'placeholder'}" title="ArgoCD Installed">CD</span>
          </span>
        </div>
      </td>
      <td class="tabular"><strong>${c.nodes}</strong></td>
      <td class="tabular" style="color:var(--text-secondary);">${c.licNodes}</td>
      <td class="tabular">
        <button class="badge badge-lic" style="cursor:pointer;" onclick="openLicenseModal(${c.id})" title="View node license breakdown">
          ${c.licenses}
        </button>
      </td>
      <td class="tabular">${c.vcpus.toLocaleString()}</td>
      <td class="tabular" style="color:var(--text-secondary);">${c.licVcpus.toLocaleString()}</td>
      <td>
        <div class="console-actions">
          <button class="btn-icon" style="color:var(--accent);" title="Open OpenShift Console" onclick="showToast('Opening console for ${c.name}')">
            <i class="fas fa-arrow-up-right-from-square"></i>
          </button>
          <button class="btn-icon" title="Copy API URL (${apiUrl})" onclick="copyApiUrl('${apiUrl}')">
            <i class="fas fa-copy"></i>
          </button>
        </div>
      </td>
      <td><span class="badge badge-dc">${c.dc}</span></td>
      <td>${envBadge(c.env)}</td>
      <td class="tabular" style="color:var(--text-secondary);">${c.version}</td>
      <td>
        <div class="row-actions">
          <button class="btn-icon" title="Refresh cluster telemetry" onclick="showToast('Refreshing ${c.name}...')">
            <i class="fas fa-rotate"></i>
          </button>
          <button class="btn-icon" title="Cluster Technical Details & Operators" onclick="openClusterDetailsModal(${c.id})">
            <i class="fas fa-eye"></i>
          </button>
        </div>
      </td>
    </tr>
  `;
  }).join('') || `<tr><td colspan="11" style="text-align:center; padding:32px; color:var(--text-muted);">No clusters match your current filters.</td></tr>`;
}

// =========================================================================
// 2. CLUSTER WORKSPACE (Replaces the 45-cluster sidebar accordion tree!)
// =========================================================================
function renderClusterWorkspace() {
  const clusters = getClusters();
  const c = clusters.find(x => x.id === state.selectedClusterId) || clusters[0];
  const tab = state.subTab || 'nodes';

  setBreadcrumbs([
    { label: 'Fleet', onClick: "navigate('dashboard')" },
    { label: 'All Clusters', onClick: "navigate('dashboard')" },
    { label: c.name }
  ]);

  const tabs = [
    { id: 'nodes', label: 'Nodes', count: c.nodes },
    { id: 'machines', label: 'Machines', count: c.nodes },
    { id: 'machinesets', label: 'MachineSets', count: 6 },
    { id: 'projects', label: 'Projects', count: 38 },
    { id: 'storage', label: 'PV/PVC Storage', count: 24 },
    { id: 'autoscalers', label: 'Autoscalers', count: 4 },
    ...(c.sm ? [{ id: 'sm', label: 'Service Mesh' }] : []),
    ...(c.cd ? [{ id: 'cd', label: 'ArgoCD' }] : [])
  ];

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>
          ${statusDot(c.status)}
          ${c.name}
          ${envBadge(c.env)}
          <span class="badge badge-dc">${c.dc}</span>
        </h1>
        <p class="page-subtitle">OpenShift ${c.version} &bull; ${c.nodes} Nodes &bull; ${c.vcpus.toLocaleString()} vCPUs &bull; ${c.licenses} Licenses</p>
      </div>
      <div class="page-actions">
        <select class="form-select" onchange="openCluster(Number(this.value), '${tab}')" title="Switch active cluster">
          ${clusters.map(cl => `<option value="${cl.id}" ${cl.id === c.id ? 'selected' : ''}>${cl.name} (${cl.env})</option>`).join('')}
        </select>
        <button class="btn btn-secondary" onclick="showToast('Refreshing ${c.name}...')">
          <i class="fas fa-rotate"></i> Refresh
        </button>
        <button class="btn btn-primary" onclick="showToast('Opening OpenShift Console for ${c.name}')">
          <i class="fas fa-arrow-up-right-from-square"></i> Open Console
        </button>
      </div>
    </div>

    <div class="tab-bar">
      ${tabs.map(t => `
        <button class="tab-btn ${tab === t.id ? 'active' : ''}" onclick="openCluster(${c.id}, '${t.id}')">
          ${t.label}
          ${t.count !== undefined ? `<span class="tab-count tabular">${t.count}</span>` : ''}
        </button>
      `).join('')}
    </div>

    <div class="card">
      <div class="card-header">
        <div class="card-title"><i class="fas fa-layer-group" style="color:var(--accent);"></i> ${tabs.find(t => t.id === tab)?.label || 'Resources'} — ${c.name}</div>
        <div class="toolbar-group">
          <button class="btn btn-secondary btn-sm" onclick="showToast('Exported ${c.name}_${tab}.csv')">
            <i class="fas fa-file-csv"></i> Export CSV
          </button>
        </div>
      </div>
      <div class="table-wrap">
        ${renderClusterResourceTable(c, tab)}
      </div>
    </div>
  `;
}

function renderClusterResourceTable(c, tab) {
  if (tab === 'nodes') {
    const sampleNodes = [
      { name: `${c.name.toLowerCase().replace(/\s+/g,'-')}-master-0`, role: 'control-plane', status: 'Ready', cpu: 8, mem: '32 GiB', lic: 0, reason: 'Control plane (exempt)' },
      { name: `${c.name.toLowerCase().replace(/\s+/g,'-')}-infra-0`, role: 'infra', status: 'Ready', cpu: 16, mem: '64 GiB', lic: 0, reason: 'Infra workload (exempt)' },
      { name: `${c.name.toLowerCase().replace(/\s+/g,'-')}-worker-0`, role: 'worker', status: 'Ready', cpu: 16, mem: '64 GiB', lic: 4, reason: 'Billable worker (16 vCPU)' },
      { name: `${c.name.toLowerCase().replace(/\s+/g,'-')}-worker-1`, role: 'worker', status: 'Ready', cpu: 16, mem: '64 GiB', lic: 4, reason: 'Billable worker (16 vCPU)' },
      { name: `${c.name.toLowerCase().replace(/\s+/g,'-')}-worker-2`, role: 'worker', status: 'Ready', cpu: 32, mem: '128 GiB', lic: 8, reason: 'Billable worker (32 vCPU)' }
    ];
    return `
      <table class="data-table">
        <thead><tr><th>Node Name</th><th>Role</th><th>Status</th><th>vCPU</th><th>Memory</th><th>Licenses</th><th>Licensing Reason</th></tr></thead>
        <tbody>
          ${sampleNodes.map(n => `
            <tr>
              <td style="font-family:monospace; font-size:12.5px;">${n.name}</td>
              <td><span class="badge badge-neutral">${n.role}</span></td>
              <td><span class="badge badge-prod">${n.status}</span></td>
              <td class="tabular">${n.cpu}</td>
              <td class="tabular">${n.mem}</td>
              <td class="tabular">${n.lic ? `<span class="badge badge-lic">${n.lic}</span>` : '<span style="color:var(--text-muted);">0</span>'}</td>
              <td style="color:var(--text-secondary);">${n.reason}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>`;
  }
  return `
    <div class="card-body" style="color:var(--text-secondary);">
      Showing synthetic <strong>${tab.toUpperCase()}</strong> inventory for <strong>${c.name}</strong>.
      In the redesigned UI, all per-cluster resources live cleanly under these horizontal tabs instead of inside 45 nested sidebar accordions.
    </div>`;
}

// =========================================================================
// 3. CLUSTER OPERATORS (Unified with the exact same visual language!)
// =========================================================================
function renderOperators() {
  setBreadcrumbs([{ label: 'Fleet' }, { label: 'Cluster Operators' }]);
  const cols = ['CMSP PROD Central', 'CMSP PROD East', 'CMSP UAT Central', 'CORE HCI PROD West', 'APIFA DEV Central'];

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Cluster Operators</h1>
        <p class="page-subtitle">Track installed OLM operators and version drift across the fleet.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="showToast('Exported Operator_Matrix.xlsx')"><i class="fas fa-file-excel"></i> Excel</button>
        <button class="btn btn-secondary" onclick="showToast('Exported Operator_Matrix.csv')"><i class="fas fa-file-csv"></i> CSV</button>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <div class="toolbar-group">
          <div class="search-box">
            <i class="fas fa-magnifying-glass"></i>
            <input type="text" placeholder="Search operators..." oninput="filterSimpleTable(this.value, 'op-tbody')" />
          </div>
        </div>
        <div class="toolbar-group" style="font-size:12px; color:var(--text-secondary);">
          <span class="ver-pill ver-match">Consensus</span>
          <span class="ver-pill ver-drift">Version Drift</span>
          <span style="color:var(--text-muted);">&mdash; Not Installed</span>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Operator Package</th>
              <th>Consensus</th>
              ${cols.map(c => `<th>${c}</th>`).join('')}
            </tr>
          </thead>
          <tbody id="op-tbody">
            ${window.MOCK_DATA.operators.map(op => `
              <tr>
                <td style="font-weight:600;">${op.name}</td>
                <td><span class="badge badge-neutral tabular">${op.consensus}</span></td>
                ${cols.map(c => {
                  const v = op.versions[c];
                  if (!v) return `<td class="ver-none">&mdash;</td>`;
                  const cls = v === op.consensus ? 'ver-match' : 'ver-drift';
                  return `<td><span class="ver-pill ${cls}">${v}</span></td>`;
                }).join('')}
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

// =========================================================================
// 4. LICENSE ANALYTICS (MAPID)
// =========================================================================
function renderLicenseAnalytics() {
  setBreadcrumbs([{ label: 'Analytics' }, { label: 'License Analytics (MAPID)' }]);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>License Analytics (MAPID)</h1>
        <p class="page-subtitle">Red Hat OpenShift license allocation and 30-day growth by application MAPID.</p>
      </div>
      <div class="page-actions">
        <select class="form-select" onchange="showToast('Switched range to Last ' + this.value + ' Days')">
          <option value="7">Last 7 Days</option>
          <option value="30" selected>Last 30 Days</option>
          <option value="90">Last 90 Days</option>
        </select>
        <button class="btn btn-secondary" onclick="showToast('Refreshed MAPID analytics')"><i class="fas fa-rotate"></i> Refresh</button>
        <button class="btn btn-primary" onclick="showToast('Generating MAPID Chargeback Report...')"><i class="fas fa-file-arrow-down"></i> Generate Report</button>
      </div>
    </div>

    <div class="card" style="border-left: 3px solid var(--warning);">
      <div class="card-body" style="display:flex; align-items:center; justify-content:space-between; gap:16px; padding:14px 18px;">
        <div style="display:flex; align-items:center; gap:12px;">
          <i class="fas fa-triangle-exclamation" style="color:var(--warning); font-size:18px;"></i>
          <div>
            <div style="font-weight:600;">14 Unmapped Namespaces Detected (88 Licenses)</div>
            <div style="font-size:12.5px; color:var(--text-secondary);">Licensed workloads missing a valid <code>mapid</code> label across 3 clusters.</div>
          </div>
        </div>
        <button class="btn btn-secondary btn-sm" onclick="showToast('Opened Unmapped Resources Inspector')">Inspect Unmapped</button>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div class="card-title"><i class="fas fa-chart-area" style="color:var(--accent);"></i> 30-Day License Trend by Top MAPIDs</div>
      </div>
      <div class="card-body" style="height:260px;">
        <canvas id="mapid-trend-canvas"></canvas>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div class="card-title">MAPID License Breakdown</div>
        <button class="btn btn-secondary btn-sm" onclick="showToast('Exported MAPID_Breakdown.csv')"><i class="fas fa-file-csv"></i> Export CSV</button>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>MAPID</th><th>Application</th><th>Primary Env</th><th>Clusters</th><th>Nodes</th><th>vCPUs</th><th>Licenses</th><th>30d Delta</th></tr>
          </thead>
          <tbody>
            ${window.MOCK_DATA.mapids.map(m => `
              <tr>
                <td><span class="badge ${m.mapid === 'UNMAPPED' ? 'badge-danger' : 'badge-neutral'}">${m.mapid}</span></td>
                <td style="font-weight:600;">${m.app}</td>
                <td>${envBadge(m.env)}</td>
                <td class="tabular">${m.clusters}</td>
                <td class="tabular">${m.nodes}</td>
                <td class="tabular">${m.vcpus.toLocaleString()}</td>
                <td class="tabular"><span class="badge badge-lic">${m.licenses}</span></td>
                <td class="tabular" style="color:${m.delta > 0 ? 'var(--warning)' : m.delta < 0 ? 'var(--success)' : 'var(--text-muted)'}; font-weight:600;">
                  ${m.delta > 0 ? '+' + m.delta : m.delta}
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;

  const ctx = document.getElementById('mapid-trend-canvas');
  if (ctx && window.Chart) {
    state.chartInstances.push(new Chart(ctx, {
      type: 'line',
      data: {
        labels: ['Oct 15', 'Oct 20', 'Oct 25', 'Oct 30', 'Nov 4', 'Nov 10'],
        datasets: [
          { label: 'MAP-4021 (Payments)', data: [540, 548, 552, 556, 560, 568], borderColor: '#38bdf8', backgroundColor: 'rgba(56,189,248,0.08)', fill: true, tension: 0.35 },
          { label: 'MAP-1180 (Identity)', data: [472, 472, 472, 472, 472, 472], borderColor: '#34d399', tension: 0.35 },
          { label: 'MAP-7734 (Channels)', data: [352, 360, 364, 368, 372, 376], borderColor: '#a78bfa', tension: 0.35 }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { labels: { color: '#94a3b8' } } },
        scales: {
          x: { ticks: { color: '#64748b' }, grid: { color: 'rgba(148,163,184,0.08)' } },
          y: { ticks: { color: '#64748b' }, grid: { color: 'rgba(148,163,184,0.08)' } }
        }
      }
    }));
  }
}

// =========================================================================
// 5. STORAGE ANALYTICS
// =========================================================================
function renderStorageAnalytics() {
  setBreadcrumbs([{ label: 'Analytics' }, { label: 'Storage Analytics' }]);
  const rows = window.MOCK_DATA.storage.filter(s => !state.azureFilesOnly || s.azureFiles);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Storage Analytics</h1>
        <p class="page-subtitle">Persistent Volumes, PVCs, and Azure Files shares across all clusters.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="showToast('Exported Storage_Analytics.xlsx')"><i class="fas fa-file-excel"></i> Excel</button>
        <button class="btn btn-secondary" onclick="showToast('Exported Storage_Analytics.csv')"><i class="fas fa-file-csv"></i> CSV</button>
        <button class="btn btn-primary" onclick="showToast('Refreshed storage inventory')"><i class="fas fa-rotate"></i> Refresh</button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card" style="--kpi-accent: var(--accent);"><div class="kpi-label">Clusters</div><div class="kpi-value tabular">16</div></div>
      <div class="kpi-card" style="--kpi-accent: var(--success);"><div class="kpi-label">Total PVCs</div><div class="kpi-value tabular">1,284</div></div>
      <div class="kpi-card" style="--kpi-accent: var(--violet);"><div class="kpi-label">Provisioned Capacity</div><div class="kpi-value tabular">148.6 TB</div></div>
      <div class="kpi-card" style="--kpi-accent: var(--warning);"><div class="kpi-label">Azure Files Shares</div><div class="kpi-value tabular" style="color:var(--accent);">312</div></div>
    </div>

    <div class="card">
      <div class="toolbar">
        <div class="toolbar-group">
          <div class="search-box">
            <i class="fas fa-magnifying-glass"></i>
            <input type="text" placeholder="Search cluster, namespace, PVC..." oninput="filterSimpleTable(this.value, 'storage-tbody')" />
          </div>
          <div class="filter-group">
            <button class="filter-pill ${state.azureFilesOnly ? 'active' : ''}" onclick="state.azureFilesOnly=!state.azureFilesOnly; renderStorageAnalytics();">
              <i class="fas fa-folder-open" style="margin-right:4px;"></i> Azure Files Only
            </button>
          </div>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Cluster</th><th>Env</th><th>Namespace</th><th>MAPID</th><th>PVC</th><th>Capacity</th><th>Mode</th><th>StorageClass</th><th>Phase</th></tr></thead>
          <tbody id="storage-tbody">
            ${rows.map(r => `
              <tr>
                <td style="font-weight:600;">${r.cluster}</td>
                <td>${envBadge(r.env)}</td>
                <td style="font-family:monospace; font-size:12.5px;">${r.ns}</td>
                <td><span class="badge badge-neutral">${r.mapid}</span></td>
                <td>${r.pvc}</td>
                <td class="tabular">${r.gb} GB</td>
                <td><span class="badge badge-neutral">${r.mode}</span></td>
                <td style="color:var(--text-secondary);">${r.sc}</td>
                <td><span class="badge ${r.phase === 'Bound' ? 'badge-prod' : 'badge-uat'}">${r.phase}</span></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

// =========================================================================
// 6. COMPLIANCE (Consolidated sub-tabs: Run Compliance | Compliance Rules)
// =========================================================================
function renderCompliance() {
  const tab = state.subTab || 'run';
  setBreadcrumbs([{ label: 'Governance' }, { label: 'Compliance' }, { label: tab === 'run' ? 'Run Compliance' : 'Compliance Rules' }]);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Compliance</h1>
        <p class="page-subtitle">Evaluate security, RBAC, and FinOps guardrails across OpenShift clusters.</p>
      </div>
      <div class="page-actions">
        ${tab === 'run'
          ? `<button class="btn btn-primary" onclick="showToast('Started fleet compliance scan across 16 clusters')"><i class="fas fa-play"></i> Run Compliance Scan</button>`
          : `<button class="btn btn-primary" onclick="showToast('Opened New Compliance Rule editor')"><i class="fas fa-plus"></i> New Rule</button>`}
      </div>
    </div>

    <div class="tab-bar">
      <button class="tab-btn ${tab === 'run' ? 'active' : ''}" onclick="navigate('compliance', 'run')">
        <i class="fas fa-circle-check"></i> Run Compliance
      </button>
      <button class="tab-btn ${tab === 'rules' ? 'active' : ''}" onclick="navigate('compliance', 'rules')">
        <i class="fas fa-clipboard-list"></i> Compliance Rules <span class="tab-count">${window.MOCK_DATA.complianceRules.length}</span>
      </button>
    </div>

    <div class="card">
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Rule ID</th><th>Name</th><th>Bundle</th><th>Severity</th><th>Fleet Pass Rate</th><th style="text-align:right;">Actions</th></tr></thead>
          <tbody>
            ${window.MOCK_DATA.complianceRules.map(r => `
              <tr>
                <td style="font-family:monospace; font-weight:600; color:var(--accent);">${r.id}</td>
                <td style="font-weight:600;">${r.name}</td>
                <td><span class="badge badge-neutral">${r.bundle}</span></td>
                <td><span class="badge ${r.severity === 'High' ? 'badge-danger' : 'badge-uat'}">${r.severity}</span></td>
                <td style="min-width:160px;">
                  <div style="display:flex; align-items:center; gap:10px;">
                    <div class="progress-track" style="flex:1;"><div class="progress-fill" style="width:${r.passRate}%; background:${r.passRate >= 95 ? 'var(--success)' : 'var(--warning)'};"></div></div>
                    <span class="tabular" style="font-size:12.5px; font-weight:600;">${r.passRate}%</span>
                  </div>
                </td>
                <td>
                  <div class="row-actions">
                    <button class="btn btn-ghost btn-sm" onclick="showToast('Inspecting ${r.id} results')">Details</button>
                  </div>
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

// =========================================================================
// 7. REPORTS — Unified Catalog + Per-Report Runner + Admin Query Builder
// =========================================================================
const reportState = {
  activeReportId: null,
  engineFilter: 'all',
  search: '',
  builderEngine: 'k8s',
  editingReportId: null
};

function engineBadge(engine, label) {
  if (engine === 'thanos') return `<span class="badge badge-lic"><i class="fas fa-fire-flame-curved"></i> ${label}</span>`;
  if (engine === 'rbac') return `<span class="badge badge-uat"><i class="fas fa-user-shield"></i> ${label}</span>`;
  return `<span class="badge badge-dev"><i class="fas fa-cubes"></i> ${label}</span>`;
}

function openReport(reportId) {
  reportState.activeReportId = reportId;
  renderReports();
}

function renderReports() {
  if (reportState.activeReportId) {
    renderReportRunner(reportState.activeReportId);
  } else {
    renderReportCatalog();
  }
}

function renderReportCatalog() {
  setBreadcrumbs([{ label: 'Governance' }, { label: 'Reports' }]);
  const q = reportState.search.trim().toLowerCase();
  const reports = window.MOCK_DATA.reports.filter(r => {
    if (reportState.engineFilter !== 'all' && r.engine !== reportState.engineFilter) return false;
    if (q && !r.name.toLowerCase().includes(q) && !r.description.toLowerCase().includes(q)) return false;
    return true;
  });

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Reports</h1>
        <p class="page-subtitle">Run Kubernetes API and Thanos/PromQL queries across selected clusters, or build reusable reports.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-secondary" onclick="openRecentRunsModal()">
          <i class="fas fa-clock-rotate-left"></i> Recent Runs
        </button>
        ${state.isAdmin ? `
        <button class="btn btn-primary" onclick="openReportBuilder()" title="Admin only: create a new K8s API or Thanos report">
          <i class="fas fa-plus"></i> New Report
        </button>` : ''}
      </div>
    </div>

    <div class="card" style="margin-bottom:20px;">
      <div class="toolbar" style="border-bottom:none;">
        <div class="toolbar-group">
          <div class="search-box">
            <i class="fas fa-magnifying-glass"></i>
            <input type="text" placeholder="Search reports..." value="${reportState.search}"
              oninput="reportState.search=this.value; renderReportCatalog();" />
          </div>
          <div class="filter-group">
            ${[
              { id: 'all', label: 'All Engines' },
              { id: 'k8s', label: 'K8s API' },
              { id: 'thanos', label: 'Thanos / PromQL' },
              { id: 'rbac', label: 'RBAC' }
            ].map(f => `
              <button class="filter-pill ${reportState.engineFilter === f.id ? 'active' : ''}"
                onclick="reportState.engineFilter='${f.id}'; renderReportCatalog();">${f.label}</button>
            `).join('')}
          </div>
        </div>
        <span style="font-size:12.5px; color:var(--text-muted);">${reports.length} available reports</span>
      </div>
    </div>

    <div class="report-catalog-grid">
      ${reports.map(r => `
        <div class="report-card" onclick="openReport('${r.id}')">
          <div class="report-card-top">
            <h3 class="report-card-title">${r.name}</h3>
            ${engineBadge(r.engine, r.engineLabel)}
          </div>
          <p class="report-card-desc">${r.description}</p>
          <div class="report-card-footer">
            <span><i class="fas fa-clock" style="margin-right:4px;"></i> ${r.lastRun}</span>
            <div style="display:flex; gap:6px;" onclick="event.stopPropagation()">
              ${state.isAdmin && !r.builtIn ? `
                <button class="btn btn-ghost btn-sm" onclick="openReportBuilder('${r.id}')" title="Edit query definition (Admin)"><i class="fas fa-pen"></i></button>
                <button class="btn btn-danger btn-sm" onclick="deleteReport('${r.id}')" title="Delete report (Admin)"><i class="fas fa-trash"></i></button>
              ` : ''}
              <button class="btn btn-secondary btn-sm" onclick="openReport('${r.id}')">Open <i class="fas fa-arrow-right"></i></button>
            </div>
          </div>
        </div>
      `).join('')}
    </div>
  `;
}

function renderReportRunner(reportId) {
  const r = window.MOCK_DATA.reports.find(x => x.id === reportId);
  if (!r) { reportState.activeReportId = null; renderReportCatalog(); return; }

  setBreadcrumbs([
    { label: 'Governance' },
    { label: 'Reports', onClick: "reportState.activeReportId=null; renderReports();" },
    { label: r.name }
  ]);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>
          ${r.name}
          ${engineBadge(r.engine, r.engineLabel)}
        </h1>
        <p class="page-subtitle">${r.description}</p>
      </div>
      <div class="page-actions">
        ${r.id === 'namespace-cpu-hourly'
          ? `<button class="btn btn-secondary" onclick="showToast('Opened MAPID Mappings editor')"><i class="fas fa-tags"></i> MAPID Mappings</button>`
          : (state.isAdmin ? `
            <button class="btn btn-secondary" onclick="openReportBuilder('${r.id}')"><i class="fas fa-sliders"></i> Edit Query</button>
            ${!r.builtIn ? `<button class="btn btn-danger" onclick="deleteReport('${r.id}')"><i class="fas fa-trash"></i> Delete</button>` : ''}
          ` : '')}
        <button class="btn btn-secondary" onclick="showToast('Exported ${r.id}.xlsx')"><i class="fas fa-file-excel"></i> Excel</button>
        <button class="btn btn-secondary" onclick="showToast('Exported ${r.id}.csv')"><i class="fas fa-file-csv"></i> CSV</button>
        <button class="btn btn-primary" onclick="runActiveReport('${r.id}')"><i class="fas fa-play"></i> Run Report</button>
      </div>
    </div>

    <div class="card">
      <div class="toolbar">
        <div class="toolbar-group">
          <div class="search-box">
            <i class="fas fa-magnifying-glass"></i>
            <input type="text" placeholder="Filter results..." oninput="filterSimpleTable(this.value, 'report-runner-tbody')" />
          </div>
          ${r.id === 'namespace-cpu-hourly' ? `
            <select class="form-select" onchange="showToast('Loaded day ' + this.value)">
              <option>2026-11-10 (ET)</option>
              <option>2026-11-09 (ET)</option>
              <option>2026-11-08 (ET)</option>
            </select>
          ` : ''}
          ${r.engine === 'rbac' ? `
            <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px; color:var(--text-secondary); cursor:pointer;">
              <input type="checkbox" onchange="filterSimpleTable(this.checked ? 'FLAGGED' : '', 'report-runner-tbody')" />
              Hide CLEAR findings
            </label>
          ` : ''}
        </div>
        <div class="toolbar-group" style="font-size:12.5px; color:var(--text-muted);">
          <span>Last run: <strong style="color:var(--text-primary);">${r.lastRun}</strong> &bull; ${r.lastStatus}</span>
        </div>
      </div>

      ${r.engine === 'thanos' && r.config.promql ? `
        <div style="padding:10px 18px; background:rgba(15,23,42,0.55); border-bottom:1px solid var(--border-subtle); font-family:monospace; font-size:12px; color:var(--text-secondary); overflow-x:auto;">
          <span style="color:var(--accent); font-weight:600; margin-right:8px;">PromQL:</span>${r.config.promql}
        </div>
      ` : ''}

      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>${r.columns.map(col => `<th>${col}</th>`).join('')}</tr></thead>
          <tbody id="report-runner-tbody">
            ${r.rows.map(row => `
              <tr>
                ${row.map((cell, idx) => {
                  if (cell === 'FLAGGED') return `<td><span class="badge badge-danger">${cell}</span></td>`;
                  if (cell === 'REVIEW') return `<td><span class="badge badge-uat">${cell}</span></td>`;
                  if (cell === 'CLEAR') return `<td><span class="badge badge-prod">${cell}</span></td>`;
                  if (cell === 'PROD' || cell === 'UAT' || cell === 'DEV') return `<td>${envBadge(cell)}</td>`;
                  if (idx === 0) return `<td style="font-weight:600;">${cell}</td>`;
                  return `<td class="tabular">${cell}</td>`;
                }).join('')}
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function deleteReport(reportId) {
  if (!state.isAdmin) return;
  const idx = window.MOCK_DATA.reports.findIndex(x => x.id === reportId);
  if (idx === -1) return;
  const name = window.MOCK_DATA.reports[idx].name;
  window.MOCK_DATA.reports.splice(idx, 1);
  if (reportState.activeReportId === reportId) {
    reportState.activeReportId = null;
  }
  renderReports();
  showToast(`Deleted report "${name}"`);
}

function runActiveReport(reportId) {
  const r = window.MOCK_DATA.reports.find(x => x.id === reportId);
  if (!r) return;
  r.lastRun = 'Just now';
  window.MOCK_DATA.recentReportRuns.unshift({
    id: 'run-' + Math.floor(413 + Math.random() * 100),
    reportName: r.name,
    engineLabel: r.engineLabel,
    user: 'druciare',
    time: 'Just now',
    clusters: '16 / 16',
    status: 'Completed'
  });
  showToast(`Ran "${r.name}" across 16 clusters`);
  renderReportRunner(reportId);
}

function openRecentRunsModal() {
  const dialog = document.getElementById('detail-modal-dialog');
  dialog.style.maxWidth = '820px';
  document.getElementById('modal-title').innerHTML = `<i class="fas fa-clock-rotate-left" style="color:var(--accent); margin-right:8px;"></i> Recent Report Runs`;
  document.getElementById('modal-body').innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th>Report</th><th>Engine</th><th>Triggered By</th><th>Clusters</th><th>Time</th><th>Status</th></tr></thead>
        <tbody>
          ${window.MOCK_DATA.recentReportRuns.map(run => `
            <tr>
              <td style="font-weight:600;">${run.reportName}</td>
              <td><span class="badge badge-neutral">${run.engineLabel}</span></td>
              <td style="color:var(--text-secondary);">${run.user}</td>
              <td class="tabular">${run.clusters}</td>
              <td style="color:var(--text-secondary);">${run.time}</td>
              <td><span class="badge badge-prod">${run.status}</span></td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>
  `;
  document.getElementById('modal-footer').innerHTML = `<button class="btn btn-secondary" onclick="closeModal()">Close</button>`;
  document.getElementById('detail-modal').classList.add('open');
}

function openReportBuilder(editId = null) {
  reportState.editingReportId = editId;
  const existing = editId ? window.MOCK_DATA.reports.find(x => x.id === editId) : null;
  reportState.builderEngine = existing ? existing.engine : 'k8s';

  const dialog = document.getElementById('detail-modal-dialog');
  dialog.style.maxWidth = '820px';
  document.getElementById('modal-title').innerHTML = `<i class="fas fa-wand-magic-sparkles" style="color:var(--accent); margin-right:8px;"></i> ${existing ? 'Edit Report Query' : 'New Report / Query Builder'} <span class="badge badge-neutral" style="margin-left:8px;">Admin</span>`;
  renderReportBuilderBody(existing);
  document.getElementById('modal-footer').innerHTML = `
    <button class="btn btn-secondary" style="margin-right:auto;" onclick="testReportBuilderPreview()"><i class="fas fa-vial"></i> Test on 1 Cluster</button>
    <button class="btn btn-secondary" onclick="closeModal()">Cancel</button>
    <button class="btn btn-primary" onclick="saveBuiltReport()"><i class="fas fa-floppy-disk"></i> Save to Catalog</button>
  `;
  document.getElementById('detail-modal').classList.add('open');
}

function selectBuilderEngine(eng) {
  reportState.builderEngine = eng;
  const existing = reportState.editingReportId ? window.MOCK_DATA.reports.find(x => x.id === reportState.editingReportId) : null;
  renderReportBuilderBody(existing);
}

function renderReportBuilderBody(existing) {
  const eng = reportState.builderEngine;
  const nameVal = document.getElementById('rb-name')?.value || existing?.name || '';
  const descVal = document.getElementById('rb-desc')?.value || existing?.description || '';

  let engineFields = '';
  if (eng === 'k8s') {
    engineFields = `
      <div class="form-grid">
        <div class="form-field">
          <label>API Version</label>
          <input class="form-input" id="rb-apiversion" value="${existing?.config?.apiVersion || 'v1'}" placeholder="e.g. v1, apps/v1, route.openshift.io/v1" />
        </div>
        <div class="form-field">
          <label>Resource Kind</label>
          <input class="form-input" id="rb-kind" value="${existing?.config?.kind || 'Route'}" placeholder="e.g. Pod, Route, Secret, NetworkPolicy" />
        </div>
        <div class="form-field">
          <label>Field Filter (JSONPath + Operator)</label>
          <input class="form-input" id="rb-filter" value="${existing?.config?.filter || 'spec.tls.termination equals edge'}" />
        </div>
        <div class="form-field">
          <label>Namespace Exclusions</label>
          <input class="form-input" id="rb-nsexclude" value="${existing?.config?.nsExclude || 'openshift-*, kube-*'}" />
        </div>
      </div>
      <div class="form-field" style="margin-top:12px;">
        <label>Output Columns (comma-separated field paths)</label>
        <input class="form-input" id="rb-cols" value="metadata.namespace, metadata.name, spec.host, spec.tls.termination" />
      </div>
    `;
  } else if (eng === 'thanos') {
    engineFields = `
      <div class="form-field" style="margin-bottom:12px;">
        <label>PromQL Expression (executed against each cluster's Thanos endpoint)</label>
        <textarea class="form-textarea" id="rb-promql" placeholder="sum by (namespace) (...)">${existing?.config?.promql || 'topk(10, sum by (namespace, pod) (container_memory_working_set_bytes{namespace!~"openshift-.*"})) / 1024^3'}</textarea>
      </div>
      <div class="form-grid">
        <div class="form-field">
          <label>Query Mode</label>
          <select class="form-select" id="rb-qmode">
            <option value="instant">Instant Query (/api/v1/query)</option>
            <option value="range">Range Query (/api/v1/query_range)</option>
          </select>
        </div>
        <div class="form-field">
          <label>Value Unit &amp; Label Columns</label>
          <input class="form-input" id="rb-labels" value="namespace, pod (GiB)" />
        </div>
      </div>
    `;
  } else {
    engineFields = `
      <div class="form-grid">
        <div class="form-field">
          <label>Target ClusterRoles (comma-separated)</label>
          <input class="form-input" id="rb-roles" value="${existing?.config?.clusterRoles || 'cluster-admin, admin'}" />
        </div>
        <div class="form-field">
          <label>User Naming Condition</label>
          <input class="form-input" id="rb-cond" value="${existing?.config?.condition || 'not_contains "ssid"'}" />
        </div>
      </div>
    `;
  }

  document.getElementById('modal-body').innerHTML = `
    <div style="font-size:12px; font-weight:600; color:var(--text-secondary); margin-bottom:8px;">1. Select Query Engine</div>
    <div class="engine-selector-grid">
      <button type="button" class="engine-option ${eng === 'k8s' ? 'active' : ''}" onclick="selectBuilderEngine('k8s')">
        <div style="font-weight:600; margin-bottom:4px;"><i class="fas fa-cubes" style="color:var(--accent); margin-right:6px;"></i> K8s API Query</div>
        <div style="font-size:12px; color:var(--text-secondary);">Query live OpenShift resources, filter fields &amp; extract columns.</div>
      </button>
      <button type="button" class="engine-option ${eng === 'thanos' ? 'active' : ''}" onclick="selectBuilderEngine('thanos')">
        <div style="font-weight:600; margin-bottom:4px;"><i class="fas fa-fire-flame-curved" style="color:var(--violet); margin-right:6px;"></i> Thanos / PromQL</div>
        <div style="font-size:12px; color:var(--text-secondary);">Run instant or range PromQL queries across cluster monitoring.</div>
      </button>
      <button type="button" class="engine-option ${eng === 'rbac' ? 'active' : ''}" onclick="selectBuilderEngine('rbac')">
        <div style="font-weight:600; margin-bottom:4px;"><i class="fas fa-user-shield" style="color:var(--warning); margin-right:6px;"></i> RBAC Access</div>
        <div style="font-size:12px; color:var(--text-secondary);">Join RoleBindings, ClusterRoleBindings &amp; OpenShift Groups.</div>
      </button>
    </div>

    <div style="font-size:12px; font-weight:600; color:var(--text-secondary); margin-bottom:8px;">2. Report Metadata</div>
    <div class="form-grid" style="margin-bottom:14px;">
      <div class="form-field">
        <label>Report Name</label>
        <input class="form-input" id="rb-name" value="${nameVal}" placeholder="e.g. Edge TLS Routes Audit" />
      </div>
      <div class="form-field">
        <label>Short Description</label>
        <input class="form-input" id="rb-desc" value="${descVal}" placeholder="What does this query answer?" />
      </div>
    </div>

    <div style="font-size:12px; font-weight:600; color:var(--text-secondary); margin-bottom:8px;">3. Query Definition</div>
    ${engineFields}

    <div id="rb-preview" style="display:none; margin-top:16px; border:1px solid var(--border-default); border-radius:8px; overflow:hidden; background:rgba(15,23,42,0.55);"></div>
  `;
}

function testReportBuilderPreview() {
  const box = document.getElementById('rb-preview');
  const eng = reportState.builderEngine;
  box.style.display = 'block';
  box.innerHTML = `
    <div style="padding:8px 12px; border-bottom:1px solid var(--border-subtle); font-size:12px; color:var(--success); display:flex; justify-content:space-between;">
      <span><i class="fas fa-circle-check"></i> Live test succeeded on <strong>CMSP PROD Central</strong> (3 sample rows)</span>
      <span style="color:var(--text-muted);">142 ms</span>
    </div>
    <table class="data-table" style="font-size:12.5px;">
      <thead><tr><th>Cluster</th><th>Namespace</th><th>Resource / Metric</th><th>Value</th></tr></thead>
      <tbody>
        <tr><td>CMSP PROD Central</td><td>payments-core</td><td>${eng === 'thanos' ? 'payment-api-6d8f' : 'payments-edge-route'}</td><td class="tabular">${eng === 'thanos' ? '6.42 GiB' : 'edge'}</td></tr>
        <tr><td>CMSP PROD Central</td><td>identity-sso</td><td>${eng === 'thanos' ? 'keycloak-0' : 'sso-login-route'}</td><td class="tabular">${eng === 'thanos' ? '4.18 GiB' : 'edge'}</td></tr>
      </tbody>
    </table>
  `;
}

function saveBuiltReport() {
  const name = (document.getElementById('rb-name')?.value || '').trim() || 'Custom Cluster Query';
  const desc = (document.getElementById('rb-desc')?.value || '').trim() || 'Custom admin-defined fleet query.';
  const eng = reportState.builderEngine;
  const labelMap = { k8s: 'K8s API Query', thanos: 'Thanos / PromQL', rbac: 'RBAC (K8s API)' };

  const newRep = {
    id: 'custom-' + Date.now(),
    name,
    engine: eng,
    engineLabel: labelMap[eng],
    builtIn: false,
    description: desc,
    lastRun: 'Never run',
    lastStatus: 'Ready',
    config: eng === 'thanos' ? { promql: document.getElementById('rb-promql')?.value || '' } : {},
    columns: ['Cluster', 'Namespace', 'Object', 'Result'],
    rows: [
      ['CMSP PROD Central', 'payments-core', 'sample-item-0', 'Matched'],
      ['CORE HCI PROD West', 'risk-engine', 'sample-item-1', 'Matched']
    ]
  };

  window.MOCK_DATA.reports.unshift(newRep);
  closeModal();
  reportState.activeReportId = newRep.id;
  renderReports();
  showToast(`Saved "${name}" to Reports Catalog`);
}

// =========================================================================
// 8. CLUSTER CONFIG (Consolidates Clusters | Snapshots | Scheduler | DB Stats)
// =========================================================================
function renderClusterConfig() {
  const tab = state.subTab || 'clusters';
  const labels = { clusters: 'Clusters', scheduler: 'Scheduler', db: 'DB Stats' };
  setBreadcrumbs([{ label: 'System' }, { label: 'Cluster Config' }, { label: labels[tab] }]);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>Cluster Config</h1>
        <p class="page-subtitle">Manage registered OpenShift clusters, polling schedules, and database health.</p>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary" onclick="showToast('Opened Add Cluster modal')"><i class="fas fa-plus"></i> Add Cluster</button>
      </div>
    </div>

    <div class="tab-bar">
      <button class="tab-btn ${tab === 'clusters' ? 'active' : ''}" onclick="navigate('config', 'clusters')"><i class="fas fa-server"></i> Clusters</button>
      <button class="tab-btn ${tab === 'scheduler' ? 'active' : ''}" onclick="navigate('config', 'scheduler')"><i class="fas fa-clock"></i> Scheduler</button>
      <button class="tab-btn ${tab === 'db' ? 'active' : ''}" onclick="navigate('config', 'db')"><i class="fas fa-database"></i> DB Stats</button>
    </div>

    <div class="card">
      <div class="card-header">
        <div class="card-title">${labels[tab]} Management</div>
      </div>
      <div class="card-body" style="color:var(--text-secondary);">
        With Time-Travel removed, <strong>Cluster Config</strong> stays lean with just <strong>Clusters</strong>, <strong>Scheduler</strong>, and <strong>DB Stats</strong>—keeping only the latest resource inventory per cluster while lightweight metrics/license tables retain full historical trends.
      </div>
    </div>
  `;
}

// =========================================================================
// 9. APP SETTINGS (Consolidates Users | Page Access | LDAP | License | Namespace Rules)
// =========================================================================
function renderAppSettings() {
  const tab = state.subTab || 'users';
  const labels = { users: 'Users', access: 'Page Access', ldap: 'LDAP Settings', license: 'Cluster License Config', ns: 'Namespace Rules' };
  setBreadcrumbs([{ label: 'System' }, { label: 'App Settings' }, { label: labels[tab] }]);

  document.getElementById('app-view').innerHTML = `
    <div class="page-header">
      <div class="page-title-group">
        <h1>App Settings</h1>
        <p class="page-subtitle">Role-based access control, LDAP integration, licensing, and namespace exclusion rules.</p>
      </div>
      <div class="page-actions">
        ${tab === 'users'
          ? `<button class="btn btn-primary" onclick="showToast('Opened Add User dialog')"><i class="fas fa-user-plus"></i> Add User</button>`
          : `<button class="btn btn-primary" onclick="showToast('Saved ${labels[tab]}')"><i class="fas fa-floppy-disk"></i> Save Changes</button>`}
      </div>
    </div>

    <div class="tab-bar">
      <button class="tab-btn ${tab === 'users' ? 'active' : ''}" onclick="navigate('settings', 'users')"><i class="fas fa-users"></i> Users</button>
      <button class="tab-btn ${tab === 'access' ? 'active' : ''}" onclick="navigate('settings', 'access')"><i class="fas fa-lock"></i> Page Access</button>
      <button class="tab-btn ${tab === 'ldap' ? 'active' : ''}" onclick="navigate('settings', 'ldap')"><i class="fas fa-network-wired"></i> LDAP</button>
      <button class="tab-btn ${tab === 'license' ? 'active' : ''}" onclick="navigate('settings', 'license')"><i class="fas fa-file-invoice-dollar"></i> License Config</button>
      <button class="tab-btn ${tab === 'ns' ? 'active' : ''}" onclick="navigate('settings', 'ns')"><i class="fas fa-filter"></i> Namespace Rules</button>
    </div>

    <div class="card">
      ${tab === 'users' ? `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Username</th><th>Auth Source</th><th>Role</th><th>Last Active</th><th style="text-align:right;">Actions</th></tr></thead>
            <tbody>
              ${window.MOCK_DATA.users.map(u => `
                <tr>
                  <td style="font-weight:600;">${u.username}</td>
                  <td><span class="badge badge-neutral">${u.auth}</span></td>
                  <td>
                    <select class="form-select" style="height:28px; font-size:12.5px;" onchange="showToast('Updated ${u.username} role to ' + this.value)">
                      <option ${u.role === 'Admin' ? 'selected' : ''}>Admin</option>
                      <option ${u.role === 'Operator' ? 'selected' : ''}>Operator</option>
                      <option ${u.role === 'User' ? 'selected' : ''}>User</option>
                    </select>
                  </td>
                  <td style="color:var(--text-secondary);">${u.lastSeen}</td>
                  <td>
                    <div class="row-actions">
                      <button class="btn btn-danger btn-sm" onclick="showToast('Delete ${u.username} requested (mockup)')"><i class="fas fa-trash"></i></button>
                    </div>
                  </td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      ` : `<div class="card-body" style="color:var(--text-secondary);">Unified configuration panel for <strong>${labels[tab]}</strong>. All 5 App Config screens now share one consistent tabbed layout and button hierarchy.</div>`}
    </div>
  `;
}

// =========================================================================
// Modals: Cluster Technical Details, License Breakdown, Fleet Trends, Command Palette
// =========================================================================
function openClusterDetailsModal(clusterId) {
  const c = getClusters().find(x => x.id === clusterId);
  if (!c) return;
  const slug = c.name.toLowerCase().replace(/\s+/g, '');
  const ops = [
    { name: 'authentication', avail: true, prog: false, deg: false, msg: 'All is well' },
    { name: 'baremetal', avail: true, prog: false, deg: false, msg: 'Waiting for Provisioning CR on BareMetal Platform' },
    { name: 'cloud-controller-manager', avail: true, prog: false, deg: false, msg: `Cluster Cloud Controller Manager Operator is available at ${c.version}` },
    { name: 'cloud-credential', avail: true, prog: false, deg: false, msg: 'All is well' },
    { name: 'dns', avail: true, prog: false, deg: false, msg: 'DNS "default" is available.' },
    { name: 'ingress', avail: true, prog: c.status === 'upgrading', deg: c.status === 'degraded', msg: c.status === 'degraded' ? 'IngressController default is degraded (1/2 replicas)' : 'The "default" ingress controller reports Available=True.' },
    { name: 'kube-apiserver', avail: true, prog: false, deg: false, msg: 'StaticPodsAvailable: 3 nodes are active; 3 nodes are at revision 12' }
  ];

  const dialog = document.getElementById('detail-modal-dialog');
  dialog.style.maxWidth = '960px';
  document.getElementById('modal-title').textContent = `Cluster Technical Details — ${c.name}`;
  document.getElementById('modal-body').innerHTML = `
    <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap:16px; margin-bottom:16px;">
      <div class="card" style="margin:0; padding:16px; background:rgba(15,23,42,0.55);">
        <div style="font-weight:600; color:var(--accent); margin-bottom:12px;"><i class="fas fa-circle-info" style="margin-right:6px;"></i> Basic Info</div>
        <div style="display:grid; grid-template-columns:100px 1fr; row-gap:8px; font-size:13px;">
          <span style="color:var(--text-secondary);">API URL:</span><strong style="word-break:break-all;">https://api.${slug}.example.com:6443</strong>
          <span style="color:var(--text-secondary);">Console:</span><a href="#" onclick="event.preventDefault(); showToast('Opening console for ${c.name}')" style="color:var(--accent); word-break:break-all;">${c.console}</a>
          <span style="color:var(--text-secondary);">Type:</span><strong>${c.dc}</strong>
          <span style="color:var(--text-secondary);">Infra Name:</span><span style="font-family:monospace;">${slug}-wt1kr</span>
        </div>
      </div>
      <div class="card" style="margin:0; padding:16px; background:rgba(15,23,42,0.55);">
        <div style="font-weight:600; color:var(--accent); margin-bottom:12px;"><i class="fas fa-code-branch" style="margin-right:6px;"></i> Version Info</div>
        <div style="display:grid; grid-template-columns:100px 1fr; row-gap:8px; font-size:13px;">
          <span style="color:var(--text-secondary);">Desired:</span><strong>${c.version}</strong>
          <span style="color:var(--text-secondary);">Cluster ID:</span><span style="font-family:monospace; font-size:12px;">092e7ba4-73d0-43ea-86cf-32e8fa18ba41</span>
          <span style="color:var(--text-secondary);">History:</span>
          <div style="color:var(--text-secondary); line-height:1.5;">
            <div>${c.version} (Completed)</div>
            <div>4.20.23 (Completed)</div>
            <div>4.19.31 (Completed)</div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin:0; background:rgba(15,23,42,0.55);">
      <div class="card-header" style="padding:12px 16px;">
        <div class="card-title" style="color:var(--accent);"><i class="fas fa-gear"></i> Cluster Operators</div>
        <span class="badge ${c.status === 'degraded' ? 'badge-danger' : 'badge-prod'}">${c.status === 'degraded' ? '33 / 34 Healthy' : '34 / 34 Healthy'}</span>
      </div>
      <div class="table-wrap" style="max-height:280px; overflow-y:auto;">
        <table class="data-table">
          <thead><tr><th>Operator</th><th>Available</th><th>Progressing</th><th>Degraded</th><th>Message</th></tr></thead>
          <tbody>
            ${ops.map(o => `
              <tr>
                <td style="font-weight:600;">${o.name}</td>
                <td><i class="fas fa-circle-check" style="color:var(--success);"></i></td>
                <td>${o.prog ? '<i class="fas fa-spinner fa-spin" style="color:var(--accent);"></i>' : '<span style="color:var(--text-muted);">&mdash;</span>'}</td>
                <td>${o.deg ? '<i class="fas fa-circle-exclamation" style="color:var(--danger);"></i>' : '<i class="fas fa-check" style="color:var(--success);"></i>'}</td>
                <td style="color:var(--text-secondary); font-size:13px;">${o.msg}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
  document.getElementById('modal-footer').innerHTML = `
    <button class="btn btn-secondary" onclick="closeModal()">Close</button>
    <button class="btn btn-primary" onclick="closeModal(); openCluster(${c.id}, 'nodes')"><i class="fas fa-sitemap"></i> Explore Nodes &amp; Resources</button>
  `;
  document.getElementById('detail-modal').classList.add('open');
}

function openLicenseModal(clusterId) {
  document.getElementById('detail-modal-dialog').style.maxWidth = '680px';
  const c = getClusters().find(x => x.id === clusterId);
  if (!c) return;
  document.getElementById('modal-title').textContent = `License Usage — ${c.name}`;
  document.getElementById('modal-body').innerHTML = `
    <div class="kpi-grid" style="grid-template-columns:repeat(3,1fr); margin-bottom:16px;">
      <div class="kpi-card" style="padding:12px;"><div class="kpi-label">Nodes</div><div class="kpi-value tabular" style="font-size:20px;">${c.nodes}</div></div>
      <div class="kpi-card" style="padding:12px;"><div class="kpi-label">vCPUs</div><div class="kpi-value tabular" style="font-size:20px;">${c.vcpus}</div></div>
      <div class="kpi-card" style="padding:12px; --kpi-accent:var(--accent);"><div class="kpi-label">Licenses</div><div class="kpi-value tabular" style="font-size:20px; color:var(--accent);">${c.licenses}</div></div>
    </div>
    <p style="color:var(--text-secondary); margin:0 0 12px;">Click <strong>Open Cluster Explorer</strong> to inspect every node, machine, and namespace in ${c.name}.</p>
  `;
  document.getElementById('modal-footer').innerHTML = `
    <button class="btn btn-secondary" onclick="closeModal()">Close</button>
    <button class="btn btn-primary" onclick="closeModal(); openCluster(${c.id}, 'nodes')">Open Cluster Explorer</button>
  `;
  document.getElementById('detail-modal').classList.add('open');
}

const trendsState = {
  envFilters: new Set(),
  dcFilters: new Set(),
  scale: 'linear',
  days: '30',
  changesOnly: false
};

function openTrendsModal() {
  const dialog = document.getElementById('detail-modal-dialog');
  dialog.classList.add('modal-xl');
  document.getElementById('modal-title').innerHTML = `<i class="fas fa-chart-line" style="color:var(--accent); margin-right:8px;"></i> Per-Cluster License Trends`;
  renderTrendsModalBody();
  document.getElementById('modal-footer').innerHTML = `
    <span style="margin-right:auto; font-size:12px; color:var(--text-muted);">Tip: Toggle <strong>Changes Only</strong> to inspect the side-by-side MAPID change log.</span>
    <button class="btn btn-secondary" onclick="closeModal()">Close</button>
  `;
  document.getElementById('detail-modal').classList.add('open');
}

function toggleTrendsFilter(type, val) {
  const set = type === 'env' ? trendsState.envFilters : trendsState.dcFilters;
  if (set.has(val)) set.delete(val); else set.add(val);
  renderTrendsModalBody();
}

function renderTrendsModalBody() {
  clearCharts();
  const filtered = getClusters().filter(c => {
    if (trendsState.envFilters.size && !trendsState.envFilters.has(c.env)) return false;
    if (trendsState.dcFilters.size && !trendsState.dcFilters.has(c.dc)) return false;
    return c.licenses > 0;
  }).slice(0, 6);

  const changes = [
    { date: '11/09 02:00', cluster: 'CMSP DEV Central', mapid: 'MAP-5512', delta: '+16', detail: '4 worker nodes scaled up' },
    { date: '11/06 02:00', cluster: 'CORE HCI PROD West', mapid: 'MAP-4021', delta: '+12', detail: '3 worker nodes added' },
    { date: '11/03 02:00', cluster: 'CMSP UAT Central', mapid: 'MAP-7734', delta: '+8', detail: '2 worker nodes added' },
    { date: '10/29 02:00', cluster: 'CMT PROD East', mapid: 'MAP-2095', delta: '-4', detail: '1 worker node decommissioned' },
    { date: '10/24 02:00', cluster: 'PAYMENTS HCI PROD', mapid: 'MAP-4021', delta: '+8', detail: '2 worker nodes scaled up' }
  ];

  document.getElementById('modal-body').innerHTML = `
    <div style="display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; padding-bottom:12px; margin-bottom:12px; border-bottom:1px solid var(--border-subtle); flex-shrink:0;">
      <div class="toolbar-group">
        <div class="filter-group">
          ${['DEV', 'UAT', 'PROD'].map(e => `<button class="filter-pill ${trendsState.envFilters.has(e) ? 'active' : ''}" onclick="toggleTrendsFilter('env','${e}')">${e}</button>`).join('')}
        </div>
        <div class="filter-group">
          ${['AZURE', 'HCI'].map(d => `<button class="filter-pill ${trendsState.dcFilters.has(d) ? 'active' : ''}" onclick="toggleTrendsFilter('dc','${d}')">${d}</button>`).join('')}
        </div>
      </div>
      <div class="toolbar-group">
        <div class="filter-group">
          <button class="filter-pill ${trendsState.scale === 'linear' ? 'active' : ''}" onclick="trendsState.scale='linear'; renderTrendsModalBody();">Linear</button>
          <button class="filter-pill ${trendsState.scale === 'logarithmic' ? 'active' : ''}" onclick="trendsState.scale='logarithmic'; renderTrendsModalBody();">Log</button>
        </div>
        <select class="form-select" style="height:32px;" onchange="trendsState.days=this.value; renderTrendsModalBody();">
          <option value="7" ${trendsState.days==='7'?'selected':''}>Last 7d</option>
          <option value="30" ${trendsState.days==='30'?'selected':''}>Last 30d</option>
          <option value="90" ${trendsState.days==='90'?'selected':''}>Last 90d</option>
        </select>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:13px; cursor:pointer; padding:4px 10px; border-radius:6px; background:${trendsState.changesOnly ? 'var(--accent-soft)' : 'transparent'}; border:1px solid ${trendsState.changesOnly ? 'var(--accent-border)' : 'var(--border-subtle)'}; color:${trendsState.changesOnly ? 'var(--accent)' : 'var(--text-secondary)'};">
          <input type="checkbox" ${trendsState.changesOnly ? 'checked' : ''} onchange="trendsState.changesOnly=this.checked; renderTrendsModalBody();" />
          Changes Only
        </label>
      </div>
    </div>

    <div style="flex:1; min-height:0; display:flex; gap:16px;">
      ${trendsState.changesOnly ? `
        <div style="flex:0 0 38%; min-width:340px; display:flex; flex-direction:column; gap:10px; overflow:hidden; border:1px solid var(--border-subtle); border-radius:10px; background:rgba(15,23,42,0.5); padding:12px;">
          <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:6px;">
            <span style="font-size:12px; font-weight:600; text-transform:uppercase; color:var(--text-secondary);">MAPID Net Tally</span>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              <span class="badge badge-uat">MAP-4021 +20</span>
              <span class="badge badge-uat">MAP-5512 +16</span>
              <span class="badge badge-prod">MAP-2095 -4</span>
            </div>
          </div>
          <div style="flex:1; overflow-y:auto;">
            <table class="data-table" style="font-size:12.5px;">
              <thead><tr><th>Date</th><th>Cluster</th><th>MAPID</th><th>Net</th><th>Details</th></tr></thead>
              <tbody>
                ${changes.map(ch => `
                  <tr>
                    <td class="tabular" style="white-space:nowrap; color:var(--text-secondary);">${ch.date}</td>
                    <td style="font-weight:600;">${ch.cluster}</td>
                    <td><span class="badge badge-neutral">${ch.mapid}</span></td>
                    <td class="tabular" style="font-weight:700; color:${ch.delta.startsWith('+') ? 'var(--warning)' : 'var(--success)'};">${ch.delta}</td>
                    <td style="color:var(--text-secondary);">${ch.detail}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </div>
      ` : ''}
      <div style="flex:1; min-width:0; position:relative; border:1px solid var(--border-subtle); border-radius:10px; background:rgba(15,23,42,0.45); padding:14px;">
        <canvas id="modal-trends-canvas"></canvas>
      </div>
    </div>
  `;

  const palette = ['#38bdf8', '#22c55e', '#a855f7', '#f59e0b', '#fb7185', '#2dd4bf'];
  const labels = trendsState.days === '7'
    ? ['Nov 4', 'Nov 5', 'Nov 6', 'Nov 7', 'Nov 8', 'Nov 9', 'Nov 10']
    : ['Oct 15', 'Oct 20', 'Oct 25', 'Oct 30', 'Nov 4', 'Nov 10'];

  const ctx = document.getElementById('modal-trends-canvas');
  if (ctx && window.Chart) {
    state.chartInstances.push(new Chart(ctx, {
      type: 'line',
      data: {
        labels,
        datasets: filtered.map((c, idx) => {
          const base = c.licenses;
          const pts = labels.map((_, i) => Math.max(2, Math.round(base - (labels.length - 1 - i) * ((idx % 3) * 4))));
          return {
            label: `${c.name} (${c.env})`,
            data: pts,
            borderColor: palette[idx % palette.length],
            backgroundColor: palette[idx % palette.length],
            tension: 0.3,
            borderWidth: 2,
            pointRadius: 3
          };
        })
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom', labels: { color: '#cbd5e1', boxWidth: 12, padding: 14 } }
        },
        scales: {
          x: { ticks: { color: '#94a3b8' }, grid: { color: 'rgba(148,163,184,0.08)' } },
          y: { type: trendsState.scale, ticks: { color: '#94a3b8' }, grid: { color: 'rgba(148,163,184,0.08)' } }
        }
      }
    }));
  }
}

function openDesignGuideModal() {
  document.getElementById('modal-title').textContent = 'Proposed Design System & Button Hierarchy';
  document.getElementById('modal-body').innerHTML = `
    <div style="display:flex; flex-direction:column; gap:18px;">
      <div>
        <div style="font-weight:600; margin-bottom:8px;">4-Tier Semantic Button System (Replaces Bright-White Secondary Buttons)</div>
        <div class="swatch-row">
          <button class="btn btn-primary"><i class="fas fa-plus"></i> Primary (1 per view)</button>
          <button class="btn btn-secondary"><i class="fas fa-file-csv"></i> Secondary (Calm Slate)</button>
          <button class="btn btn-ghost"><i class="fas fa-rotate"></i> Ghost (Subtle)</button>
          <button class="btn btn-danger"><i class="fas fa-trash"></i> Danger (Destructive)</button>
        </div>
      </div>
      <div>
        <div style="font-weight:600; margin-bottom:8px;">Semantic Badges</div>
        <div class="swatch-row">
          <span class="badge badge-prod">PROD</span>
          <span class="badge badge-uat">UAT</span>
          <span class="badge badge-dev">DEV</span>
          <span class="badge badge-dc">AZURE</span>
          <span class="badge badge-lic">216 Licenses</span>
          <span class="mini-tag sm">SM</span>
          <span class="mini-tag cd">CD</span>
        </div>
      </div>
      <div style="font-size:13px; color:var(--text-secondary); line-height:1.6;">
        <strong>Key Structural Improvements:</strong>
        <ul style="margin:6px 0 0; padding-left:18px;">
          <li><strong>Zero nested sidebar accordions:</strong> Reduced 3-level menus + 45 cluster trees into 9 flat items in 4 groups.</li>
          <li><strong>Global Top Bar:</strong> Moved Snapshot Time-Travel out of Administration and added <code>Ctrl+K</code> Quick Cluster Switcher.</li>
          <li><strong>Cluster Workspace:</strong> Per-cluster resources (Nodes, Machines, Projects, Storage, SM, ArgoCD) live in clean horizontal tabs.</li>
          <li><strong>Unified Screen Anatomy:</strong> Consistent Page Header, Underline Tab Bar, Search/Filter Toolbar, and Table density on every screen.</li>
        </ul>
      </div>
    </div>
  `;
  document.getElementById('modal-footer').innerHTML = `<button class="btn btn-primary" onclick="closeModal()">Got it</button>`;
  document.getElementById('detail-modal').classList.add('open');
}

function closeModal() {
  document.getElementById('detail-modal').classList.remove('open');
  const dialog = document.getElementById('detail-modal-dialog');
  dialog.classList.remove('modal-xl');
  dialog.style.maxWidth = '680px';
}

function copyApiUrl(apiUrl) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(apiUrl).catch(() => {});
  }
  showToast(`Copied API URL: ${apiUrl}`);
}

// Universal Hierarchical Search (Ctrl+K)
let cmdScope = 'all';

function setCmdScope(scope) {
  cmdScope = scope;
  renderCmdResults();
}

function openCmdPalette() {
  const modal = document.getElementById('cmd-modal');
  modal.classList.add('open');
  cmdScope = 'all';
  const inp = document.getElementById('cmd-input');
  inp.value = '';
  renderCmdResults();
  setTimeout(() => inp.focus(), 20);
}

function closeCmdPalette() {
  document.getElementById('cmd-modal').classList.remove('open');
}

function renderCmdResults() {
  const q = document.getElementById('cmd-input').value.trim().toLowerCase();
  const scopeBar = document.getElementById('cmd-scope-bar');
  scopeBar.innerHTML = [
    { id: 'all', label: 'All' },
    { id: 'mapid', label: 'MAPIDs' },
    { id: 'projects', label: 'Projects' },
    { id: 'nodes', label: 'Nodes' },
    { id: 'clusters', label: 'Clusters' }
  ].map(s => `<button class="filter-pill ${cmdScope === s.id ? 'active' : ''}" onclick="setCmdScope('${s.id}')">${s.label}</button>`).join('')
  + `<span style="margin-left:auto; font-size:11.5px; color:var(--text-muted);">Try: <a href="#" onclick="event.preventDefault(); document.getElementById('cmd-input').value='4021'; renderCmdResults();" style="color:var(--accent);">4021</a> &bull; <a href="#" onclick="event.preventDefault(); document.getElementById('cmd-input').value='identity'; renderCmdResults();" style="color:var(--accent);">identity</a> &bull; <a href="#" onclick="event.preventDefault(); document.getElementById('cmd-input').value='worker'; renderCmdResults();" style="color:var(--accent);">worker</a></span>`;

  const idx = window.MOCK_DATA.searchIndex;
  const matchedMapids = window.MOCK_DATA.mapids.filter(m => !q || m.mapid.toLowerCase().includes(q) || m.app.toLowerCase().includes(q));
  const matchedProjects = idx.projects.filter(p => !q || p.name.toLowerCase().includes(q) || p.mapid.toLowerCase().includes(q) || p.app.toLowerCase().includes(q) || p.clusterName.toLowerCase().includes(q));
  const matchedNodes = idx.nodes.filter(n => !q || n.name.toLowerCase().includes(q) || n.mapid.toLowerCase().includes(q) || n.app.toLowerCase().includes(q) || n.clusterName.toLowerCase().includes(q));
  const matchedClusters = getClusters().filter(c => !q || c.name.toLowerCase().includes(q) || c.dc.toLowerCase().includes(q) || c.env.toLowerCase().includes(q)).slice(0, 6);

  let html = '';

  // 1. Hierarchical MAPID -> Cluster -> Projects & Nodes tree (shown whenever query matches a MAPID/App or scope=mapid)
  if ((cmdScope === 'all' || cmdScope === 'mapid') && (q || cmdScope === 'mapid') && matchedMapids.length) {
    html += `<div class="cmd-group-label">Applications / MAPID Hierarchy</div>`;
    html += matchedMapids.slice(0, 3).map(m => {
      const mProjects = idx.projects.filter(p => p.mapid === m.mapid);
      const mNodes = idx.nodes.filter(n => n.mapid === m.mapid);
      const clusterIds = [...new Set([...mProjects.map(p => p.clusterId), ...mNodes.map(n => n.clusterId)])];

      const branches = clusterIds.map(cid => {
        const cl = getClusters().find(c => c.id === cid);
        const cProjs = mProjects.filter(p => p.clusterId === cid);
        const cNodes = mNodes.filter(n => n.clusterId === cid);
        return `
          <div class="cmd-tree-branch">
            <div class="cmd-tree-cluster">
              <span><i class="fas fa-server" style="color:var(--accent); margin-right:6px;"></i>${cl ? cl.name : 'Cluster'}</span>
              <span style="display:flex; gap:5px;">${cl ? envBadge(cl.env) : ''} ${cl ? `<span class="badge badge-dc">${cl.dc}</span>` : ''}</span>
            </div>
            ${cProjs.map(p => `
              <div class="cmd-tree-leaf" onclick="closeCmdPalette(); openCluster(${p.clusterId}, 'projects'); showToast('Opened Projects in ${p.clusterName} (${p.name})');">
                <span><i class="fas fa-folder" style="color:var(--accent); margin-right:6px;"></i>Project: <strong style="color:var(--text-primary);">${p.name}</strong></span>
                <span style="font-size:11px; color:var(--text-muted);">Jump to Projects &rarr;</span>
              </div>
            `).join('')}
            ${cNodes.map(n => `
              <div class="cmd-tree-leaf" onclick="closeCmdPalette(); openCluster(${n.clusterId}, 'nodes'); showToast('Opened Nodes in ${n.clusterName} (${n.name})');">
                <span><i class="fas fa-microchip" style="color:var(--success); margin-right:6px;"></i>Node: <span style="font-family:monospace; color:var(--text-primary);">${n.name}</span></span>
                <span class="tabular" style="font-size:11.5px;">${n.vcpu} vCPU &bull; <span style="color:var(--violet);">${n.licenses} Lic</span></span>
              </div>
            `).join('')}
          </div>
        `;
      }).join('');

      return `
        <div class="cmd-tree-card">
          <div class="cmd-tree-header" onclick="closeCmdPalette(); navigate('license'); showToast('Filtered License Analytics to ${m.mapid}');">
            <div style="display:flex; align-items:center; gap:8px;">
              <span class="badge badge-lic">${m.mapid}</span>
              <strong style="font-size:13.5px;">${m.app}</strong>
            </div>
            <span class="tabular" style="font-size:12px; color:var(--text-secondary);">${m.clusters} clusters &bull; ${m.nodes} nodes &bull; <strong>${m.licenses} Lic</strong></span>
          </div>
          ${branches || `<div style="padding:8px 12px; font-size:12px; color:var(--text-muted);">Click header to view full breakdown in License Analytics.</div>`}
        </div>
      `;
    }).join('');
  }

  // 2. Direct Projects matches
  if ((cmdScope === 'projects' || (cmdScope === 'all' && q && !matchedMapids.length)) && matchedProjects.length) {
    html += `<div class="cmd-group-label">Projects / Namespaces</div>`;
    html += matchedProjects.map(p => `
      <div class="cmd-item" onclick="closeCmdPalette(); openCluster(${p.clusterId}, 'projects');">
        <div class="cmd-item-left"><i class="fas fa-folder" style="color:var(--accent); width:16px;"></i> <strong>${p.name}</strong> <span style="color:var(--text-muted);">in ${p.clusterName}</span></div>
        <div style="display:flex; gap:6px;"><span class="badge badge-neutral">${p.mapid}</span> ${envBadge(p.env)}</div>
      </div>
    `).join('');
  }

  // 3. Direct Nodes matches
  if ((cmdScope === 'nodes' || (cmdScope === 'all' && q)) && matchedNodes.length) {
    html += `<div class="cmd-group-label">Nodes</div>`;
    html += matchedNodes.slice(0, 5).map(n => `
      <div class="cmd-item" onclick="closeCmdPalette(); openCluster(${n.clusterId}, 'nodes');">
        <div class="cmd-item-left"><i class="fas fa-microchip" style="color:var(--success); width:16px;"></i> <span style="font-family:monospace; font-size:12.5px;">${n.name}</span> <span style="color:var(--text-muted); font-size:12px;">(${n.clusterName})</span></div>
        <div style="display:flex; gap:6px;"><span class="badge badge-neutral">${n.mapid}</span> <span class="badge badge-lic">${n.licenses} Lic</span></div>
      </div>
    `).join('');
  }

  // 4. Clusters
  if ((cmdScope === 'all' || cmdScope === 'clusters') && matchedClusters.length) {
    html += `<div class="cmd-group-label">Clusters</div>`;
    html += matchedClusters.map(c => `
      <div class="cmd-item" onclick="closeCmdPalette(); openCluster(${c.id});">
        <div class="cmd-item-left">${statusDot(c.status)} <strong>${c.name}</strong></div>
        <div style="display:flex; gap:6px;">${envBadge(c.env)} <span class="badge badge-dc">${c.dc}</span></div>
      </div>
    `).join('');
  }

  document.getElementById('cmd-results').innerHTML = html || `<div style="padding:24px; text-align:center; color:var(--text-muted);">No matching MAPIDs, clusters, projects, or nodes.</div>`;
}

// Helpers
function filterSimpleTable(query, tbodyId) {
  const q = query.trim().toLowerCase();
  document.querySelectorAll(`#${tbodyId} tr`).forEach(tr => {
    tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
  });
}

let toastTimer;
function showToast(msg) {
  const t = document.getElementById('toast');
  document.getElementById('toast-msg').textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

// Keyboard shortcuts
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    openCmdPalette();
  } else if (e.key === 'Escape') {
    closeCmdPalette();
    closeModal();
  }
});

// Boot
window.addEventListener('DOMContentLoaded', () => {
  document.getElementById('nav-cluster-count').textContent = window.MOCK_DATA.clusters.length;
  render();
});
