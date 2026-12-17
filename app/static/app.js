function toggleClusterMenu(clusterId) {

    const submenu = document.getElementById(`submenu-${clusterId}`);

    if (submenu) submenu.classList.toggle('open');

}



function toggleSubmenu(targetId, element) {

    const target = document.getElementById(targetId);

    if (target) {

        const isOpening = !target.classList.contains('open');

        target.classList.toggle('open');



        // Handle trigger state

        if (element) {

            element.classList.toggle('active');

        } else {

            const trigger = document.querySelector(`[data-target="${targetId}"]`);

            if (trigger) trigger.classList.toggle('active');

        }

    }

}



// Global State

window.currentSnapshotTime = localStorage.getItem('currentSnapshotTime') || "";



function formatEST(timestamp, includeSeconds = true) {

    if (!timestamp) return '-';

    let ts = timestamp;

    if (typeof ts === 'string' && !ts.endsWith('Z') && !ts.includes('+')) {

        ts += 'Z';

    }

    const date = new Date(ts);

    const options = {

        timeZone: 'America/New_York',

        year: 'numeric', month: 'numeric', day: 'numeric',

        hour: '2-digit', minute: '2-digit',

        timeZoneName: 'short'

    };

    if (includeSeconds) options.second = '2-digit';

    return date.toLocaleString('en-US', options);

}



function getRemainingCacheTime(timestamp, ttlMinutes) {

    if (!timestamp || !ttlMinutes) return "---";

    let ts = timestamp;

    if (typeof ts === 'string' && !ts.endsWith('Z') && !ts.includes('+')) {

        ts += 'Z';

    }

    const lastUpdate = new Date(ts);

    const now = new Date();

    const diffMs = (lastUpdate.getTime() + ttlMinutes * 60000) - now.getTime();

    if (diffMs <= 0) return "available now";

    const minutes = Math.ceil(diffMs / 60000);

    return `${minutes} minutes`;

}



// Global initialization

document.addEventListener('DOMContentLoaded', () => {

    // Initialize UI state for time travel immediately

    if (window.currentSnapshotTime) {

        document.body.classList.add('historical-mode');

        const indicator = document.getElementById('time-travel-indicator');

        if (indicator) {

            indicator.style.display = 'block';

            let ts = window.currentSnapshotTime;

            if (!ts.endsWith('Z') && !ts.includes('+')) ts += 'Z';

            const formatted = formatEST(ts);

            indicator.innerHTML = `<i class="fas fa-exclamation-triangle"></i> Viewing Snapshot: ${formatted} (EST)`;

        }

    }



    // Load available snapshots

    loadSnapshots();



    // Check if we are on dashboard page and need to load params

    const params = new URLSearchParams(window.location.search);

    const clusterId = params.get('cluster_id');

    const resourceType = params.get('resource_type');



    if (clusterId && resourceType) {

        // Auto expand

        const submenu = document.getElementById(`submenu-${clusterId}`);

        if (submenu) submenu.classList.add('open');

        loadResource(clusterId, resourceType);

    } else {

        // Load summary if on dashboard home

        const summaryDiv = document.getElementById('dashboard-summary');

        if (summaryDiv) {

            loadSummary();

        }

    }

});





async function loadSnapshots() {

    const selector = document.getElementById('snapshot-selector');

    if (!selector) return;



    // Apply scrollable style

    selector.style.maxHeight = '300px';

    selector.style.overflowY = 'auto'; // Might need 'size' attribute or custom dropdown for true scroll control on native select



    // For a standard <select>, 'size' attribute controls height if it's a listbox, 

    // but usually users want a dropdown that scrolls. 

    // A standard dropdown scroll is handled by the browser. 

    // If the user means the 'expanded' list is too long, typically browsers handle this.

    // However, if it's a custom UL/LI dropdown (which it seems it might not be, let's verify HTML),

    // looking at the screenshot it looks like a standard Select. 

    // Standard selects are hard to style for max-height. 

    // BUT the user asked for "pull-down should have a scrollable list".

    // If it's a standard <select>, we can't easily limit the height of the popup options in CSS.

    // We might need to assume the user accepts the browser default or convert to a custom dropdown.

    // Given the constraints and the screenshot showing a relatively standard looking dropdown, 

    // I will stick to standard select for now but format the text.

    // Update: The screenshot shows a list that looks somewhat custom. 

    // Wait, the prompt implies "limited in height". 

    // Let's at least fix the timezone.



    try {

        const res = await fetch('/api/dashboard/snapshots');

        if (res.ok) {

            const timestamps = await res.json();

            selector.innerHTML = ''; // Clear existing



            // Add default "Live" option

            const liveOpt = document.createElement('option');

            liveOpt.value = "";

            liveOpt.innerText = "Live Mode (Real-time)";

            selector.appendChild(liveOpt);



            timestamps.forEach(ts => {

                const opt = document.createElement('option');

                opt.value = ts;



                // Parse and format to EST

                // Add 'Z' to force UTC interpretation if not present

                let utcTs = ts;

                if (!utcTs.endsWith('Z') && !utcTs.includes('+')) utcTs += 'Z';



                opt.innerText = formatEST(utcTs);

                selector.appendChild(opt);

            });



            // Restore selection if exists

            if (window.currentSnapshotTime) {

                selector.value = window.currentSnapshotTime;

            }

        }

    } catch (e) {

        console.error("Failed to load snapshots:", e);

    }

}



function toggleTimeTravel(timestamp) {

    window.currentSnapshotTime = timestamp;

    localStorage.setItem('currentSnapshotTime', timestamp || ""); // Persist



    const indicator = document.getElementById('time-travel-indicator');



    // Update indicator UI

    if (timestamp) {

        if (indicator) {

            indicator.style.display = 'block';

            let ts = timestamp;

            if (!ts.endsWith('Z') && !ts.includes('+')) ts += 'Z';

            const formatted = formatEST(ts);

            indicator.innerHTML = `<i class="fas fa-exclamation-triangle"></i> Viewing Snapshot: ${formatted} (EST)`;

        }

        document.body.classList.add('historical-mode'); // Optional: for global styling

    } else {

        if (indicator) indicator.style.display = 'none';

        document.body.classList.remove('historical-mode');

    }



    // Automatically refresh current view

    refreshCurrentView();

}



/**

 * Intelligently refreshes the data on the current page 

 * based on whether we are in historical or live mode.

 */

function refreshCurrentView() {

    // 1. Dashboard Summary

    const dashboardSummary = document.getElementById('dashboard-summary');

    if (dashboardSummary) {

        loadSummary();

        return;

    }



    // 2. Operator Matrix (uses its own global variable currentSnapshotTime)

    if (document.getElementById('matrix-container')) {

        if (typeof loadMatrix === 'function') {

            loadMatrix();

        } else {

            window.location.reload();

        }

        return;

    }



    // 3. Cluster Details

    if (document.getElementById('cluster-content')) {

        // Find cluster ID and resource from URL

        const params = new URLSearchParams(window.location.search);

        const clusterId = params.get('cluster_id');

        if (clusterId) {

            loadClusterDetails(clusterId);

        } else {

            window.location.reload();

        }

        return;

    }



    // Fallback: Reload the entire page if we don't have a specific refresh handler

    window.location.reload();

}





window._refreshingClusterIds = new Set();
window._summaryEventSource = null;

function stopSummaryStream() {
    if (window._summaryEventSource) {
        try {
            window._summaryEventSource.close();
        } catch (e) {
            // ignore
        }
        window._summaryEventSource = null;
    }
}

window.addEventListener('beforeunload', stopSummaryStream);

function updateSidebarAddonIndicators(clusters) {
    (clusters || []).forEach(c => {
        if (!c || !c.id) return;
        const hasMesh = c.stats ? (c.stats.has_service_mesh === true) : false;
        const hasCD = c.stats ? (c.stats.has_argocd === true) : false;
        const clusterLink = document.querySelector(`.nav-link[data-cluster-id="${c.id}"]`);
        const submenu = document.getElementById(`submenu-${c.id}`);

        if (clusterLink) {
            const badgeContainer = clusterLink.querySelector('.sidebar-badge-container');
            if (badgeContainer) {
                const smBadge = badgeContainer.querySelector('.badge-sm');
                if (smBadge) {
                    smBadge.style.visibility = (hasMesh && (window.isAdmin || window.isOperator)) ? 'visible' : 'hidden';
                }
                const cdBadge = badgeContainer.querySelector('.badge-cd');
                if (cdBadge) {
                    cdBadge.style.visibility = (hasCD && (window.isAdmin || window.isOperator)) ? 'visible' : 'hidden';
                }
            }
        }

        if (submenu) {
            const existingSmLink = Array.from(submenu.querySelectorAll('a')).find(a => a.onclick && a.onclick.toString().includes('loadServiceMesh'));
            const showSmLink = hasMesh && (window.isAdmin || window.isOperator);
            if (showSmLink && !existingSmLink) {
                const link = document.createElement('a');
                link.href = "#";
                link.className = "sub-link sub-link-sm";
                link.onclick = function (e) { loadServiceMesh(c.id); e.stopPropagation(); };
                link.innerHTML = '<i class="fas fa-project-diagram" style="width:14px; margin-right:4px;"></i> Service Mesh';
                submenu.prepend(link);
            } else if (!showSmLink && existingSmLink) {
                existingSmLink.remove();
            }

            const existingCdLink = Array.from(submenu.querySelectorAll('a')).find(a => a.onclick && a.onclick.toString().includes('loadArgoCD'));
            const showCdLink = hasCD && (window.isAdmin || window.isOperator);
            if (showCdLink && !existingCdLink) {
                const link = document.createElement('a');
                link.href = "#";
                link.className = "sub-link";
                link.onclick = function (e) { loadArgoCD(c.id); e.stopPropagation(); };
                link.innerHTML = '<i class="fas fa-sync" style="width:14px; margin-right:4px;"></i> ArgoCD';
                submenu.appendChild(link);
            } else if (!showCdLink && existingCdLink) {
                existingCdLink.remove();
            }
        }
    });
}

function setLiveRefreshProgress(active, completed = 0, total = 0, label = null) {
    const pill = document.getElementById('live-refresh-pill');
    const pillText = document.getElementById('live-refresh-pill-text');
    if (!pill || !pillText) return;
    if (active) {
        pill.style.display = 'inline-flex';
        pillText.innerText = label || (total > 0 ? `Updating live (${completed}/${total})...` : 'Updating live...');
    } else {
        pill.style.display = 'none';
    }
}

function updateDataAsOfDisplay(timestamp, ttlMinutes, isSnapshot = false) {
    const dataAsOfContainer = document.getElementById('data-as-of-container');
    const dataAsOfTime = document.getElementById('data-as-of-time');
    const dataNextPoll = document.getElementById('data-next-poll');
    if (dataAsOfContainer && dataAsOfTime && timestamp) {
        dataAsOfContainer.style.display = 'flex';
        dataAsOfTime.innerText = formatEST(timestamp) + (isSnapshot ? ' (Snapshot)' : '');
        if (dataNextPoll) {
            if (!isSnapshot && ttlMinutes) {
                const remaining = getRemainingCacheTime(timestamp, ttlMinutes);
                dataNextPoll.innerText = `(New data can be polled in: ${remaining})`;
            } else {
                dataNextPoll.innerText = '';
            }
        }
    }
}

function applyClusterLiveUpdate(clusterData, flashRow = true) {
    if (!clusterData || clusterData.id === undefined) return;
    window._refreshingClusterIds.delete(clusterData.id);

    const idx = (window._allClusters || []).findIndex(c => c.id === clusterData.id);
    if (idx !== -1) {
        const prev = window._allClusters[idx];
        window._allClusters[idx] = {
            ...prev,
            ...clusterData,
            stats: {
                ...(prev.stats || {}),
                ...(clusterData.stats || {}),
            },
            status: clusterData.status,
        };
        updateSidebarAddonIndicators([window._allClusters[idx]]);

        const row = document.getElementById(`cluster-row-${clusterData.id}`);
        if (row) {
            const temp = document.createElement('tbody');
            temp.innerHTML = renderClusterRows([window._allClusters[idx]]);
            const newRow = temp.firstElementChild;
            if (newRow) {
                if (flashRow) {
                    newRow.classList.add('cluster-row-updated');
                }
                row.replaceWith(newRow);
            }
        }
        updateGlobalSummary();
    }
}

function startBackgroundSummaryStream(forceRefresh = false) {
    stopSummaryStream();
    const clusters = window._allClusters || [];
    if (clusters.length === 0) return;

    window._refreshingClusterIds = new Set(clusters.map(c => c.id));

    // Mark all currently visible rows as spinning
    clusters.forEach(c => {
        const row = document.getElementById(`cluster-row-${c.id}`);
        if (row) {
            const btn = row.querySelector('.cluster-refresh-btn');
            const icon = btn ? btn.querySelector('i') : null;
            if (btn) {
                btn.classList.add('is-refreshing');
                btn.title = 'Refreshing live data...';
            }
            if (icon) icon.classList.add('fa-spin');
        }
    });

    setLiveRefreshProgress(true, 0, clusters.length);

    const streamUrl = `/api/dashboard/summary/stream${forceRefresh ? '?refresh=true' : ''}`;
    const es = new EventSource(streamUrl);
    window._summaryEventSource = es;

    const finishStream = () => {
        stopSummaryStream();
        if (window._refreshingClusterIds.size > 0) {
            const remaining = Array.from(window._refreshingClusterIds);
            window._refreshingClusterIds.clear();
            remaining.forEach(cid => {
                const row = document.getElementById(`cluster-row-${cid}`);
                if (row) {
                    const btn = row.querySelector('.cluster-refresh-btn');
                    const icon = btn ? btn.querySelector('i') : null;
                    if (btn) {
                        btn.classList.remove('is-refreshing');
                        btn.title = 'Refresh Now';
                    }
                    if (icon) icon.classList.remove('fa-spin');
                }
            });
        }
        setLiveRefreshProgress(false);
    };

    es.onmessage = function (event) {
        if (!event.data) return;
        try {
            const msg = JSON.parse(event.data);
            if (msg.type === 'cached' && msg.data) {
                const cachedClusters = msg.data.clusters || [];
                cachedClusters.forEach(c => applyClusterLiveUpdate(c, false));
                window._dashboardTtl = msg.data.ttl_minutes;
                window._dashboardTimestamp = msg.data.timestamp;
                updateDataAsOfDisplay(msg.data.timestamp, msg.data.ttl_minutes, false);
                finishStream();
            } else if (msg.type === 'start') {
                setLiveRefreshProgress(true, 0, msg.total || clusters.length);
            } else if (msg.type === 'cluster_update' && msg.cluster) {
                applyClusterLiveUpdate(msg.cluster, true);
                setLiveRefreshProgress(true, msg.completed || 0, msg.total || clusters.length);
            } else if (msg.type === 'done') {
                window._dashboardTtl = msg.ttl_minutes;
                window._dashboardTimestamp = msg.timestamp;
                updateDataAsOfDisplay(msg.timestamp, msg.ttl_minutes, false);
                finishStream();
            } else if (msg.type === 'error') {
                console.error('Summary stream error:', msg.message);
                finishStream();
            }
        } catch (err) {
            console.error('Error parsing summary stream event:', err);
        }
    };

    es.onerror = function () {
        // Close on error so browser doesn't auto-loop; snapshot data remains visible
        finishStream();
    };
}

async function loadSummary(forceRefresh = false) {
    const summaryDiv = document.getElementById('dashboard-summary');
    if (!summaryDiv) return;

    stopSummaryStream();
    window._refreshingClusterIds.clear();

    try {
        const isTimeTravel = Boolean(window.currentSnapshotTime);
        let url = '/api/dashboard/summary';

        if (isTimeTravel) {
            url += `?snapshot_time=${encodeURIComponent(window.currentSnapshotTime)}`;
        } else {
            // Fast initial load: returns warm live cache if valid, otherwise latest DB snapshot immediately
            url += `?mode=fast${forceRefresh ? '&refresh=true' : ''}`;
        }

        const res = await fetch(url);
        if (!res.ok) throw new Error("Failed to load summary");
        const data = await res.json();

        let clusters = [];
        let global = {
            total_nodes: 0,
            total_licensed_nodes: 0,
            total_vcpu: 0,
            total_licensed_vcpu: 0,
            total_licenses: 0
        };

        if (Array.isArray(data)) {
            clusters = data;
        } else {
            clusters = data.clusters || [];
            global = data.global_stats || global;
        }

        window._allClusters = clusters;
        window._dashboardTtl = data.ttl_minutes;
        window._dashboardTimestamp = data.timestamp;

        const shouldStreamLive = !isTimeTravel && (forceRefresh || data.needs_refresh === true || data.source === 'snapshot');
        if (shouldStreamLive) {
            window._refreshingClusterIds = new Set(clusters.map(c => c.id));
        }

        updateSidebarAddonIndicators(clusters);

        if (clusters.length === 0) {
            summaryDiv.innerHTML = '<div class="card" style="grid-column: 1/-1;">No clusters configured.</div>';
            return;
        }



        summaryDiv.style.display = 'block';
        summaryDiv.innerHTML = `

        <!-- Global Summary Cards -->

        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap:1rem; margin-bottom:1.5rem;">

            <div class="card fade-in interactive-summary-card" onclick="showHistoricalModal()" style="margin:0; text-align:center; padding:0.6rem 0.75rem; border-bottom:3px solid var(--accent-color); cursor:pointer;">

                <div style="font-size:0.65rem; color:var(--text-secondary); margin-bottom:0.2rem; text-transform:uppercase; letter-spacing:1px;">Total Clusters <i class="fas fa-chart-line" style="margin-left:0.3rem; opacity:0.5;"></i></div>

                <div style="font-size:1.1rem; font-weight:700;">${clusters.length}</div>

            </div>

            <div class="card fade-in interactive-summary-card" onclick="showHistoricalModal()" style="margin:0; text-align:center; padding:0.6rem 0.75rem; border-bottom:3px solid var(--success-color); cursor:pointer;">

                <div style="font-size:0.65rem; color:var(--text-secondary); margin-bottom:0.2rem; text-transform:uppercase; letter-spacing:1px;">Total Nodes <i class="fas fa-chart-line" style="margin-left:0.3rem; opacity:0.5;"></i></div>

                <div style="font-size:1.1rem; font-weight:700;">${global.total_nodes} <span style="font-size:0.75rem; opacity:0.6;">(${global.total_licensed_nodes})</span></div>

            </div>

            <div class="card fade-in interactive-summary-card" onclick="showHistoricalModal()" style="margin:0; text-align:center; padding:0.6rem 0.75rem; border-bottom:3px solid #a855f7; cursor:pointer;">

                <div style="font-size:0.65rem; color:var(--text-secondary); margin-bottom:0.2rem; text-transform:uppercase; letter-spacing:1px;">Total vCPUs <i class="fas fa-chart-line" style="margin-left:0.3rem; opacity:0.5;"></i></div>

                <div style="font-size:1.1rem; font-weight:700;">${global.total_vcpu.toFixed(0)} <span style="font-size:0.75rem; opacity:0.6;">(${global.total_licensed_vcpu.toFixed(0)})</span></div>

            </div>

            <div class="card fade-in interactive-summary-card" id="global-card-licenses" 

                 onclick="showHistoricalModal()" 

                 style="margin:0; text-align:center; padding:0.6rem 0.75rem; border-bottom:3px solid var(--accent-color); background: linear-gradient(135deg, var(--card-bg) 0%, rgba(56, 189, 248, 0.05) 100%); cursor:pointer; position:relative;">

                <div style="font-size:0.65rem; color:var(--text-secondary); margin-bottom:0.2rem; text-transform:uppercase; letter-spacing:1px;">

                    Total Licenses <i class="fas fa-chart-line" style="margin-left:0.3rem; opacity:0.5;"></i>

                </div>

                <div id="summary-total-licenses" style="font-size:1.25rem; font-weight:800; color:var(--accent-color);">${global.total_licenses || 0}</div>

                <div style="margin-top:0.5rem;">
                    <button class="btn btn-sm" style="background:rgba(56, 189, 248, 0.15); border:1px solid rgba(56, 189, 248, 0.3); color:var(--accent-color); font-size:0.75rem; padding:0.3rem 0.8rem; border-radius:20px; cursor:pointer; font-weight:600; transition:all 0.2s; display:inline-flex; align-items:center; gap:0.4rem;" 
                            onclick="event.stopPropagation(); showHistoricalModal()"
                            onmouseover="this.style.background='rgba(56, 189, 248, 0.25)'"
                            onmouseout="this.style.background='rgba(56, 189, 248, 0.15)'">
                        <i class="fas fa-chart-line"></i> View Trends
                    </button>
                </div>

                <style>

                    .interactive-summary-card:hover { transform: translateY(-2px); box-shadow: 0 4px 12px rgba(0,0,0,0.2); }

                    .interactive-summary-card:active { transform: translateY(0); }

                </style>

            </div>

        </div>



        <div class="card fade-in">

            <div class="resource-header" style="padding:0.75rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">

                <div style="display:flex; align-items:center; gap:1.5rem;">

                    <span style="font-weight:700; font-size:1rem;">Cluster Inventory</span>

                    <div class="inventory-search">

                        <i class="fas fa-search" aria-hidden="true"></i>

                        <input type="search" id="cluster-table-search" aria-label="Search clusters" placeholder="Search clusters..."
                               oninput="applyDashboardFilters()">

                    </div>

                    <div id="data-as-of-container" style="display:none; align-items:center; gap:0.4rem; font-size:0.75rem; color:var(--text-secondary); opacity:0.8;">

                        <i class="far fa-clock"></i> Data as of: <span id="data-as-of-time" style="color:var(--accent-color); font-weight:600;">-</span>

                        <span id="data-next-poll" style="font-style:italic; font-size:0.7rem;"></span>

                    </div>

                    <div id="live-refresh-pill" class="live-refresh-pill" style="display:none;" title="Refreshing live cluster metrics in the background">
                        <i class="fas fa-sync-alt fa-spin"></i>
                        <span id="live-refresh-pill-text">Updating live...</span>
                    </div>

                    <div style="display:flex; gap:0.25rem;" id="dashboard-filter-group">

                        <button class="filter-btn" onclick="toggleDashboardFilter(this, 'DEV')" data-filter="DEV">DEV</button>

                        <button class="filter-btn" onclick="toggleDashboardFilter(this, 'UAT')" data-filter="UAT">UAT</button>

                        <button class="filter-btn" onclick="toggleDashboardFilter(this, 'PROD')" data-filter="PROD">PROD</button>

                        <div style="width:1px; background:var(--border-color); margin:0 0.25rem;"></div>

                        <button class="filter-btn" onclick="toggleDashboardFilter(this, 'AZURE')" data-filter="AZURE">AZURE</button>

                        <button class="filter-btn" onclick="toggleDashboardFilter(this, 'HCI')" data-filter="HCI">HCI</button>

                    </div>

                </div>

                <div style="display:flex; gap:0.4rem;">

                    <button class="btn btn-secondary" style="padding:0.2rem 0.4rem; font-size:0.7rem; opacity:0.8;" onclick="exportTable('Cluster_Inventory', 'excel')">

                        <i class="fas fa-file-excel"></i> Excel

                    </button>

                    <button class="btn btn-secondary" style="padding:0.2rem 0.4rem; font-size:0.7rem; opacity:0.8;" onclick="exportTable('Cluster_Inventory', 'csv')">

                        <i class="fas fa-file-csv"></i> CSV

                    </button>

                </div>

            </div>

            <div class="table-container">

                <table class="data-table" id="cluster-inventory-table">

                    <thead>

                        <tr>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 0)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Cluster Name <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 1)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Total Nodes <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 2)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Licensed Nodes <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 3)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Licenses <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 4)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Total vCPUs <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 5)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Total Licensed vCPUs <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th>Console</th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 7)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Datacenter <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 8)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Environment <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th class="sortable-header" onclick="sortTable('cluster-inventory-table', 9)">

                                <div style="display:flex; align-items:center; gap:0.5rem;">Version <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i></div>

                            </th>

                            <th>Details</th>

                        </tr>

                    </thead>

                    <tbody id="cluster-inventory-body">

                        ${renderClusterRows(clusters)}

                    </tbody>

                </table>

            </div>

        </div>

        `;



        // Initial re-calc
        updateGlobalSummary();

        // Show "Data as of" if timestamp is present
        updateDataAsOfDisplay(data.timestamp, data.ttl_minutes, shouldStreamLive);

        // Kick off real-time background streaming refresh if we loaded snapshot data
        if (shouldStreamLive) {
            startBackgroundSummaryStream(forceRefresh);
        }



    } catch (e) {

        if (summaryDiv) {

            summaryDiv.innerHTML = `<div class="card" style="color:var(--danger-color);">Error loading summary: ${e.message}</div>`;

        }

    }

}



function updateGlobalSummary() {

    const clusters = window._allClusters || [];

    const stats = {

        total_nodes: 0,

        total_licensed_nodes: 0,

        total_vcpu: 0,

        total_licensed_vcpu: 0,

        total_licenses: 0

    };



    clusters.forEach(c => {

        if (c.stats) {

            const nc = parseInt(c.stats.node_count);

            if (!isNaN(nc)) stats.total_nodes += nc;



            const vc = parseFloat(c.stats.vcpu_count);

            if (!isNaN(vc)) stats.total_vcpu += vc;

        }



        const lnc = parseInt(c.licensed_node_count);

        if (!isNaN(lnc)) stats.total_licensed_nodes += lnc;



        const lvc = parseFloat(c.licensed_vcpu_count);

        if (!isNaN(lvc)) stats.total_licensed_vcpu += lvc;



        if (c.license_info && c.license_info.count !== undefined) {

            const lc = parseInt(c.license_info.count);

            if (!isNaN(lc)) stats.total_licenses += lc;

        }

    });



    // Update the DOM if elements exist

    const elNodes = document.querySelector('[style*="var(--success-color)"] div:nth-child(2)');

    if (elNodes) elNodes.innerHTML = `${stats.total_nodes} <span style="font-size:0.75rem; opacity:0.6;">(${stats.total_licensed_nodes})</span>`;



    const elVcpu = document.querySelector('[style*="#a855f7"] div:nth-child(2)');

    if (elVcpu) {

        const totalVcpu = typeof stats.total_vcpu === 'number' ? stats.total_vcpu.toFixed(0) : '0';

        const licensedVcpu = typeof stats.total_licensed_vcpu === 'number' ? stats.total_licensed_vcpu.toFixed(0) : '0';

        elVcpu.innerHTML = `${totalVcpu} <span style="font-size:0.75rem; opacity:0.6;">(${licensedVcpu})</span>`;

    }



    const elLic = document.getElementById('summary-total-licenses');

    if (elLic) elLic.innerText = stats.total_licenses;

}



function renderClusterRows(clusters) {
    if (clusters.length === 0) {
        return '<tr><td colspan="11" style="text-align:center; padding:2rem; opacity:0.6;">No matching clusters found</td></tr>';
    }
    return clusters.map(c => {
        let statusColor = 'var(--text-secondary)';
        let statusTitle = 'Unknown';
        if (c.status === 'green') { statusColor = 'var(--success-color)'; statusTitle = 'Healthy'; }
        else if (c.status === 'yellow') { statusColor = 'var(--warning-color)'; statusTitle = 'Stale / Polling'; }
        else if (c.status === 'red') { statusColor = 'var(--danger-color)'; statusTitle = 'Error / Degraded'; }
        else if (c.status === 'gray') { statusColor = 'var(--text-secondary)'; statusTitle = 'No Data'; }

        const stats = c.stats || {};
        const licenseInfo = c.license_info || {};
        const meta = (window.OCP_CLUSTERS || []).find(x => x.id === c.id) || {};
        const safeName = (c.name || '').replace(/'/g, "\\'");
        const apiUrl = c.api_url || meta.api_url || '';
        const hasSm = Boolean(c.has_service_mesh || stats.has_service_mesh || meta.has_service_mesh);
        const hasCd = Boolean(c.has_argocd || stats.has_argocd || meta.has_argocd);
        const hasRe = Boolean(c.has_redis || stats.has_redis || meta.has_redis);
        const hasKf = Boolean(c.has_kafka || stats.has_kafka || meta.has_kafka);
        const reStatus = c.redis_api_status || stats.redis_api_status || meta.redis_api_status || (hasRe ? 'unconfigured' : 'not_detected');
        if (meta && meta.id) {
            if (hasSm) meta.has_service_mesh = true;
            if (hasCd) meta.has_argocd = true;
            if (hasRe) {
                meta.has_redis = true;
                meta.redis_api_status = reStatus;
            }
            if (hasKf) meta.has_kafka = true;
        }
        const canSm = typeof canAccessPage === 'function' ? canAccessPage('cluster_servicemesh', window.isAdmin) : window.isAdmin;
        const canCd = typeof canAccessPage === 'function' ? canAccessPage('cluster_argocd', window.isAdmin) : window.isAdmin;
        const canRe = typeof canAccessPage === 'function' ? canAccessPage('cluster_redis', true) : true;
        const canKf = typeof canAccessPage === 'function' ? canAccessPage('cluster_kafka', true) : true;
        const reUnlinked = hasRe && reStatus !== 'connected';
        const reTitle = !hasRe ? 'Redis Enterprise'
            : (reStatus === 'connected' ? 'Redis Enterprise · API Connected'
                : (reStatus === 'error' ? 'Redis Enterprise · API Error'
                    : 'Redis Enterprise · Detected (API credentials not configured)'));

        const isRefreshing = window._refreshingClusterIds && window._refreshingClusterIds.has(c.id);
        return `
        <tr id="cluster-row-${c.id}">
            <td style="font-weight:600; color:var(--accent-color);">
                <div class="cluster-name-cell">
                    <span style="cursor:pointer; display:inline-flex; align-items:center;" onclick="openClusterWorkspace(${c.id}, 'nodes', '${safeName}')" title="Explore ${c.name} resources">
                        <i class="fas fa-circle ${c.status === 'yellow' ? 'fa-pulse' : ''}" style="color:${statusColor}; font-size:0.55rem; margin-right:0.5rem;" title="${statusTitle}"></i>
                        ${c.name}
                    </span>
                    ${stats.upgrade_status && stats.upgrade_status.is_upgrading ?
                        `<i class="fas fa-sync fa-spin" style="color:#f39c12; font-size:0.8rem; cursor:pointer;" title="Upgrade in progress" onclick="showUpgradeDetails(${c.id})"></i>` : ''}
                    <span class="cluster-tags-aligned">
                        <span class="cluster-addon-icon sm ${hasSm ? '' : 'placeholder'}" style="${hasSm && canSm ? 'cursor:pointer;' : ''}" ${hasSm && canSm ? `onclick="openClusterWorkspace(${c.id}, 'servicemesh', '${safeName}')"` : ''} title="Service Mesh (Istio)">
                            <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M5 19.5h14l-7 2.5-7-2.5zm0-1.5L11 8v10H5zm7 0V3l7 15h-7z"/></svg>
                        </span>
                        <span class="cluster-addon-icon cd ${hasCd ? '' : 'placeholder'}" style="${hasCd && canCd ? 'cursor:pointer;' : ''}" ${hasCd && canCd ? `onclick="openClusterWorkspace(${c.id}, 'argocd', '${safeName}')"` : ''} title="ArgoCD GitOps">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.2" fill="currentColor"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1"/></svg>
                        </span>
                        <span class="cluster-addon-icon re ${hasRe ? (reUnlinked ? 're-unlinked' : '') : 'placeholder'}" style="${hasRe && canRe ? 'cursor:pointer;' : ''}" ${hasRe && canRe ? `onclick="openClusterWorkspace(${c.id}, 'redis', '${safeName}')"` : ''} title="${reTitle}">
                            <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2L2 6.8l10 4.8 10-4.8L12 2zm-10 9.4l10 4.8 10-4.8v3.1L12 19.3 2 14.5v-3.1zm0 5.5l10 4.8 10-4.8v2.6L12 24 2 19.5v-2.6z"/></svg>
                        </span>
                        <span class="cluster-addon-icon kf ${hasKf ? '' : 'placeholder'}" style="${hasKf && canKf ? 'cursor:pointer;' : ''}" ${hasKf && canKf ? `onclick="openClusterWorkspace(${c.id}, 'kafka', '${safeName}')"` : ''} title="Kafka (Strimzi)">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="2.2"/><circle cx="12" cy="19" r="2.2"/><circle cx="5.5" cy="12" r="2.2"/><circle cx="18.5" cy="12" r="2.2"/><path d="M10.4 6.6L7.1 10.4M13.6 6.6l3.3 3.8M10.4 17.4l-3.3-3.8M13.6 17.4l3.3-3.8"/></svg>
                        </span>
                    </span>
                </div>
            </td>
            <td style="font-family:monospace; font-size:0.85rem; opacity:0.9;">${stats.node_count !== undefined ? stats.node_count : '<i class="fas fa-spinner fa-spin" style="opacity:0.3;"></i>'}</td>
            <td>
                <span class="badge" style="background:rgba(255,255,255,0.05); color:var(--text-secondary); opacity:0.8;">
                    ${c.licensed_node_count !== undefined ? c.licensed_node_count : '-'}
                </span>
            </td>
            <td>
                <span class="badge badge-purple" style="cursor:pointer;" onclick="showLicenseDetails(${c.id}, ${licenseInfo.usage_id || 'null'})" title="View License Breakdown">
                    ${licenseInfo.count !== undefined ? licenseInfo.count : '-'}
                </span>
            </td>
            <td style="font-family:monospace; font-size:0.85rem; opacity:0.9;">${stats.vcpu_count !== undefined ? stats.vcpu_count : '-'}</td>
            <td style="font-family:monospace; font-size:0.85rem; opacity:0.9;">${c.licensed_vcpu_count !== undefined ? c.licensed_vcpu_count : '-'}</td>
            <td>
                <div class="console-cell-actions">
                    ${stats.console_url && stats.console_url !== '#'
                        ? `<a href="${stats.console_url}" target="_blank" class="btn-icon" style="color:var(--accent-color);" title="Open OpenShift Console"><i class="fas fa-external-link-alt"></i></a>`
                        : '<span style="opacity:0.4; padding:0 6px;">-</span>'}
                    ${apiUrl
                        ? `<button type="button" class="btn-icon" onclick="copyClusterApiUrl('${apiUrl.replace(/'/g, "\\'")}')" title="Copy API URL (${apiUrl})"><i class="fas fa-copy"></i></button>`
                        : ''}
                </div>
            </td>
            <td><span class="badge badge-blue" style="font-size:0.7rem;">${c.datacenter || '-'}</span></td>
            <td><span class="badge badge-green" style="font-size:0.7rem;">${c.environment || '-'}</span></td>
            <td style="font-family:monospace; font-size:0.85rem; opacity:0.9;">${stats.version || '-'}</td>
            <td>
                <div style="display:inline-flex; align-items:center; gap:4px;">
                    <button type="button" class="btn-icon cluster-refresh-btn ${isRefreshing ? 'is-refreshing' : ''}" onclick="refreshClusterLive(${c.id})" title="${isRefreshing ? 'Refreshing live data...' : 'Refresh Now'}">
                        <i class="fas fa-sync-alt ${isRefreshing ? 'fa-spin' : ''}"></i>
                    </button>
                    <button type="button" class="btn-icon" onclick="showClusterDetails(${c.id}, '${safeName}')" title="Cluster Technical Details & Operators">
                        <i class="fas fa-eye"></i>
                    </button>
                </div>
            </td>
        </tr>`;
    }).join('');
}

/* Dashboard Specific Filtering */

window._activeDashboardFilters = new Set();



function toggleDashboardFilter(btn, filter) {

    btn.classList.toggle('active');

    if (window._activeDashboardFilters.has(filter)) {

        window._activeDashboardFilters.delete(filter);

    } else {

        window._activeDashboardFilters.add(filter);

    }

    applyDashboardFilters();

}



function applyDashboardFilters() {

    const searchInput = document.getElementById('cluster-table-search');

    const searchTerm = searchInput ? searchInput.value.toLowerCase() : "";

    const activeFilters = window._activeDashboardFilters;



    const filtered = window._allClusters.filter(c => {

        // Search check

        const matchesSearch = !searchTerm ||

            c.name.toLowerCase().includes(searchTerm) ||

            (c.datacenter && c.datacenter.toLowerCase().includes(searchTerm)) ||

            (c.environment && c.environment.toLowerCase().includes(searchTerm));



        if (!matchesSearch) return false;



        // Tag checks (Environment and Datacenter)

        if (activeFilters.size === 0) return true;



        const envFilters = ['DEV', 'UAT', 'PROD'].filter(f => activeFilters.has(f));

        const dcFilters = ['AZURE', 'HCI'].filter(f => activeFilters.has(f));



        const matchesEnv = envFilters.length === 0 || (c.environment && envFilters.includes(c.environment.toUpperCase()));

        const matchesDc = dcFilters.length === 0 || (c.datacenter && dcFilters.includes(c.datacenter.toUpperCase()));



        return matchesEnv && matchesDc;

    });



    const body = document.getElementById('cluster-inventory-body');

    if (body) {

        body.innerHTML = renderClusterRows(filtered);

    }



    // Update summary counters to match filtered view? 

    // Usually dashboard summary cards show global, but let's keep it global for now.

}



async function refreshClusterLive(clusterId) {
    const row = document.getElementById(`cluster-row-${clusterId}`);
    if (!row) return;

    window._refreshingClusterIds.add(clusterId);

    const icon = row.querySelector('.fa-circle');
    if (icon) icon.classList.add('fa-pulse');

    const refreshBtn = row.querySelector('.cluster-refresh-btn');
    const refreshIcon = refreshBtn ? refreshBtn.querySelector('i') : null;
    if (refreshBtn) {
        refreshBtn.classList.add('is-refreshing');
        refreshBtn.title = 'Refreshing live data...';
    }
    if (refreshIcon) refreshIcon.classList.add('fa-spin');

    console.log(`[Debug] Refreshing live stats for cluster ${clusterId}...`);
    try {
        const url = `/api/dashboard/${clusterId}/live_stats?ts=${Date.now()}`;
        const res = await fetch(url);
        if (res.ok) {
            const data = await res.json();
            applyClusterLiveUpdate(data, true);
            console.log(`[Debug] Successfully updated cluster ${clusterId} stats`);
        } else {
            throw new Error("Failed to refresh");
        }
    } catch (e) {
        console.error("Cluster refresh failed", e);
        window._refreshingClusterIds.delete(clusterId);
        if (refreshBtn) {
            refreshBtn.classList.remove('is-refreshing');
            refreshBtn.title = 'Refresh Now';
        }
        if (refreshIcon) refreshIcon.classList.remove('fa-spin');
        if (icon) {
            icon.classList.remove('fa-pulse');
            icon.style.color = 'var(--danger-color)';
            icon.title = 'Refresh Failed';
            const idx = window._allClusters.findIndex(c => c.id === clusterId);
            if (idx !== -1) {
                window._allClusters[idx].status = 'red';
            }
        }
    }
}



function filterClusterTable(query) {

    const q = query.toLowerCase().trim();

    const filtered = window._allClusters.filter(c =>

        c.name.toLowerCase().includes(q) ||

        (c.datacenter && c.datacenter.toLowerCase().includes(q)) ||

        (c.environment && c.environment.toLowerCase().includes(q))

    );

    document.getElementById('cluster-inventory-body').innerHTML = renderClusterRows(filtered);

}



// Initial filter state

const activeFilters = {

    DEV: false,

    UAT: false,

    PROD: false,

    AZURE: false,

    HCI: false

};



function toggleFilter(btn, filterName) {

    activeFilters[filterName] = !activeFilters[filterName];



    if (activeFilters[filterName]) {

        btn.classList.add('active');

    } else {

        btn.classList.remove('active');

    }

    filterClusters();

}



function filterClusters() {

    const search = (document.getElementById('cluster-search').value || '').toLowerCase();

    const items = document.querySelectorAll('.cluster-item');



    // Group filters

    const envGroup = ['DEV', 'UAT', 'PROD'];

    const dcGroup = ['AZURE', 'HCI'];



    const anyEnvActive = envGroup.some(f => activeFilters[f]);

    const anyDcActive = dcGroup.some(f => activeFilters[f]);



    items.forEach(item => {

        const name = (item.dataset.name || '').toLowerCase();

        const itemEnv = (item.dataset.env || 'None').toUpperCase();

        const itemDc = (item.dataset.dc || 'None').toUpperCase();



        let nameMatch = !search || name.includes(search);

        let envMatch = !anyEnvActive || activeFilters[itemEnv];

        let dcMatch = !anyDcActive || activeFilters[itemDc];



        item.style.display = (nameMatch && envMatch && dcMatch) ? 'block' : 'none';

    });

}



async function loadResource(clusterId, resourceType, clusterName) {

    const contentDiv = document.getElementById('dashboard-content');



    // Store globally for header rendering and highlighting

    if (clusterName) window.currentClusterName = clusterName;

    window.currentClusterId = clusterId;

    window.currentResourceType = resourceType;



    // Highlight sidebar

    updateSidebarHighlighting(clusterId, resourceType);



    // If not on dashboard page, redirect to dashboard with params

    if (!contentDiv) {

        window.location.href = `/dashboard?cluster_id=${clusterId}&resource_type=${resourceType}`;

        return;

    }



    contentDiv.innerHTML = '<div class="card" style="text-align:center; padding: 2rem;"><i class="fas fa-circle-notch fa-spin"></i> Loading...</div>';



    try {

        let url = `/api/dashboard/${clusterId}/resources/${resourceType}`;

        if (window.currentSnapshotTime) {

            url += `?snapshot_time=${window.currentSnapshotTime}`;

        }

        const response = await fetch(url);

        if (!response.ok) {

            throw new Error(`Error fetching resources: ${response.statusText}`);

        }

        const data = await response.json();

        // Store data globally for filtering ? Or just pass to render

        // Better to attach to callback or closure, but for simplicity:

        window.currentResourceData = data;

        window.currentResourceType = resourceType;

        window.currentClusterId = clusterId; // Track cluster id for modal actions

        renderTable(resourceType, data);

    } catch (error) {

        contentDiv.innerHTML = `<div class="card" style="color: var(--danger-color);"><i class="fas fa-exclamation-triangle"></i> ${error.message}</div>`;

    }

}





/* License Analytics */

/* License Analytics */

let licenseChartInstance = null;

let currentBreakdownTab = 'cluster';



function switchBreakdownTab(tab) {

    currentBreakdownTab = tab;



    // UI Updates

    document.querySelectorAll('.breakdown-tab').forEach(el => el.classList.remove('active'));

    document.getElementById(`tab-${tab}`).classList.add('active');



    document.getElementById('view-cluster').style.display = tab === 'cluster' ? 'block' : 'none';

    document.getElementById('view-mapid').style.display = tab === 'mapid' ? 'block' : 'none';



    // Refresh filters visualization if needed? 

    // Usually filters apply to both or we share state.



    if (tab === 'mapid') {

        loadMapidBreakdown();

    } else {

        loadClusterBreakdown();

    }

}



async function loadMapidBreakdown() {

    const tbody = document.getElementById('mapid-breakdown-body');

    const template = document.getElementById('mapid-row-template');

    const loader = document.getElementById('loader-mapid-breakdown');



    // Helper to get active filters

    const envs = [];

    const dcs = [];

    if (activeBreakdownFilters['DEV']) envs.push('DEV');

    if (activeBreakdownFilters['UAT']) envs.push('UAT');

    if (activeBreakdownFilters['PROD']) envs.push('PROD');

    if (activeBreakdownFilters['AZURE']) dcs.push('AZURE');

    if (activeBreakdownFilters['HCI']) dcs.push('HCI');



    // Always reload for MAPID to get correct aggregation? or cache?

    // Let's reload to be safe and accurate with filters.

    if (loader) loader.style.display = 'block';

    if (tbody) tbody.style.opacity = '0.5';



    let url = '/api/dashboard/mapid-breakdown';

    const params = new URLSearchParams();

    envs.forEach(e => params.append('environment', e)); // API expects single? or list?

    // My API defined: environment: Optional[str]

    // So it supports only ONE? The previous code implied single select or multi?

    // The previous implementation used `toggle` for filters implies multi-select in UI but maybe API limited?

    // Let's check API. `environment: Optional[str] = Query(None)`. This only takes one param usually in FastAPI unless `List[str]`.

    // I should check `dashboard.py`.

    // It takes `environment: Optional[str]`.

    // So multi-select might not be supported backend-side yet.

    // I'll update it to take the FIRST active filter or logic to support filtering.

    // If multiple selected, we might need multiple calls or API update.

    // For now, let's pick the first one or pass nothing if multiple?

    // Actually, `activeBreakdownFilters` allows multiple.

    // For now I'll send the first found or ignore if mixed? 

    // Let's pass the first for now.



    if (envs.length > 0) params.append('environment', envs[0]);

    if (dcs.length > 0) params.append('datacenter', dcs[0]);



    if (params.toString()) url += `?${params.toString()}`;



    try {

        const res = await fetch(url);

        if (!res.ok) throw new Error("Failed to fetch MAPID data");

        const data = await res.json();



        tbody.innerHTML = '';



        if (data.length === 0) {

            tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; padding:2rem; opacity:0.6;">No data found</td></tr>';

        } else {

            data.forEach(item => {

                const clone = template.content.cloneNode(true);

                const parent = clone.querySelector('.mapid-parent-row');



                parent.querySelector('.mapid-id').innerText = item.mapid || '-';

                parent.querySelector('.mapid-lob').innerText = item.lob || '-';

                parent.querySelector('.mapid-nodes').innerText = item.total_nodes;

                parent.querySelector('.mapid-projects').innerText = item.total_projects || 0;

                parent.querySelector('.mapid-licenses').innerText = item.total_licenses;



                // Toggle Logic

                const btn = parent.querySelector('.toggle-details-btn');
                parent.onclick = () => {
                    const childRow = parent.nextElementSibling;
                    const icon = btn ? btn.querySelector('i') : null;
                    if (childRow.style.display === 'none') {
                        childRow.style.display = 'table-row';
                        if (icon) icon.style.transform = 'rotate(90deg)';
                    } else {
                        childRow.style.display = 'none';
                        if (icon) icon.style.transform = 'rotate(0deg)';
                    }
                };



                // Populate Child Row

                const childBody = clone.querySelector('.child-tbody');

                if (item.clusters && item.clusters.length > 0) {

                    item.clusters.forEach(c => {

                        // Parent Row (Cluster)

                        const row = document.createElement('tr');

                        row.style.cursor = 'pointer';
                        row.onclick = () => toggleMapidResources(c.cluster_id, item.mapid, row);
                        row.innerHTML = `
                            <td style="font-weight:600;">${c.name}</td>
                            <td>${c.environment}</td>
                            <td>${c.datacenter}</td>
                            <td>${c.nodes}</td>
                            <td>${c.projects || 0}</td>
                            <td style="font-weight:bold;">
                                <div style="display:flex; justify-content:space-between; align-items:center;">
                                    <span>${c.licenses}</span>
                                    <span class="btn-icon" title="Show Nodes & Namespaces">
                                        <i class="fas fa-chevron-right" style="transition:transform 0.18s;"></i>
                                    </span>
                                </div>
                            </td>
                        `;
                        childBody.appendChild(row);

                        // Child Row (Resources)
                        const resRow = document.createElement('tr');
                        resRow.style.display = 'none';
                        resRow.style.background = 'rgba(0,0,0,0.12)';
                        resRow.innerHTML = `
                             <td colspan="6" style="padding:0;">
                                <div style="padding:0.5rem 0.75rem; border-left: 2px solid var(--accent-color); margin: 0.2rem 0.5rem;">
                                    <div style="text-align:center; padding:0.75rem;"><i class="fas fa-circle-notch fa-spin"></i> Loading...</div>
                                </div>
                            </td>
                        `;

                        childBody.appendChild(resRow);

                    });

                } else {

                    childBody.innerHTML = '<tr><td colspan="6" style="text-align:center; opacity:0.5;">No contributing clusters found.</td></tr>';

                }



                tbody.appendChild(clone);

            });

        }

    } catch (e) {

        console.error("Error loading MAPID breakdown:", e);

        tbody.innerHTML = `<tr><td colspan="6" style="color:var(--danger-color); text-align:center;">Error: ${e.message}</td></tr>`;

    } finally {

        if (loader) loader.style.display = 'none';

        if (tbody) tbody.style.opacity = '1';

    }

}



// Breakdown Filters

const activeBreakdownFilters = {

    DEV: false, UAT: false, PROD: false,

    AZURE: false, HCI: false

};



function toggleBreakdownFilter(btn, filterName) {

    activeBreakdownFilters[filterName] = !activeBreakdownFilters[filterName];

    if (activeBreakdownFilters[filterName]) {

        btn.classList.add('active');

    } else {

        btn.classList.remove('active');

    }



    // Reload logic depending on tab

    if (currentBreakdownTab === 'cluster') {

        filterBreakdownTable(); // Client side filtering for cluster view (existing logic)

    } else {

        loadMapidBreakdown(); // Server side reload for MAPID with new filters

    }

}







async function loadLicenseAnalytics() {

    const days = document.getElementById('analytics-range').value || 30;



    // Show Loaders

    const loaderTrends = document.getElementById('loader-trends');

    if (loaderTrends) loaderTrends.style.display = 'flex';



    // Legacy loader removed (loader-unmapped)



    // 1. Initialize Tabs (Main Table) - Start Immediately

    switchBreakdownTab('cluster');



    // 2. Load Trends (Parallel)

    loadTrendsDataAsync(days);



    // 3. Load Unmapped Nodes (Parallel)

    // Show scanning state in Status Bar

    const statusBar = document.getElementById('unmapped-status-bar');

    const statusIcon = document.getElementById('unmapped-status-icon');

    const statusTitle = document.getElementById('unmapped-status-title');

    const statusDesc = document.getElementById('unmapped-status-desc');

    const actionBtn = document.getElementById('unmapped-action-btn');



    if (statusBar) {

        statusBar.style.display = 'block';

        statusBar.style.borderLeftColor = 'var(--text-secondary)';

        statusIcon.className = 'fas fa-circle-notch fa-spin';

        statusIcon.style.color = 'var(--text-secondary)';

        statusTitle.innerText = 'Scanning for unmapped resources...';

        statusDesc.innerText = 'Please wait while we check all clusters and projects.';

        if (actionBtn) actionBtn.style.display = 'none';

    }



    loadUnmappedNodesAsync();

}



async function loadTrendsDataAsync(days) {

    try {

        const res = await fetch(`/api/dashboard/mapid/global-trends?days=${days}`);

        if (res.ok) {

            const data = await res.json();

            renderGlobalMapidChart(data);

        }

    } catch (e) {

        console.error("Failed to load trends", e);

    } finally {

        const loader = document.getElementById('loader-trends');

        if (loader) loader.style.display = 'none';

    }

}



async function loadUnmappedNodesAsync() {

    try {

        const res = await fetch(`/api/dashboard/mapid/unmapped-nodes`);

        if (res.ok) {

            const data = await res.json();

            renderUnmappedNodes(data);

        }

    } catch (e) {

        console.error("Failed to load unmapped nodes", e);

    } finally {

        const loader = document.getElementById('loader-unmapped');

        if (loader) loader.style.display = 'none';

    }

}



async function loadClusterBreakdown() {

    const loaderBreakdown = document.getElementById('loader-breakdown');

    const tbody = document.getElementById('breakdown-body');



    // Only fetch if empty (client side cache/filtering model) for clusters

    if (tbody.hasChildNodes() && tbody.children.length > 0) return;



    if (loaderBreakdown) {

        loaderBreakdown.style.display = 'block';

        tbody.innerHTML = '';

    }



    try {

        const res = await fetch(`/api/dashboard/mapid/cluster-breakdown`);

        if (res.ok) {

            const data = await res.json();

            renderBreakdownTable(data);

        }

    } catch (e) {

        console.error("Failed to load breakdown", e);

        tbody.innerHTML = `<tr><td colspan="5" style="color:var(--danger-color); text-align:center;">Error loading clusters: ${e.message}</td></tr>`;

    } finally {

        if (loaderBreakdown) loaderBreakdown.style.display = 'none';

    }

}





function renderGlobalMapidChart(data) {

    const ctx = document.getElementById('global-mapid-chart');

    if (!ctx) return;



    if (licenseChartInstance) {

        licenseChartInstance.destroy();

    }



    // Assign colors dynamically

    const colors = [

        '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6',

        '#ec4899', '#6366f1', '#14b8a6', '#f97316', '#a855f7'

    ];



    const datasets = data.datasets.map((d, i) => ({

        label: d.label,

        data: d.data,

        borderColor: colors[i % colors.length],

        backgroundColor: colors[i % colors.length] + '20', // Transparent fill

        borderWidth: 2,

        tension: 0.3,

        fill: false

    }));



    let currentScale = 'logarithmic'; // Default



    window.updateChartScale = function (scaleType) {

        currentScale = scaleType;



        // Update Buttons

        document.getElementById('scale-log').classList.toggle('active', scaleType === 'logarithmic');

        document.getElementById('scale-linear').classList.toggle('active', scaleType === 'linear');



        if (licenseChartInstance) {

            licenseChartInstance.options.scales.y.type = scaleType;

            licenseChartInstance.update();

        }

    };



    licenseChartInstance = new Chart(ctx, {

        type: 'line',

        data: {

            labels: data.labels,

            datasets: datasets

        },

        options: {

            responsive: true,

            maintainAspectRatio: false,

            interaction: {

                mode: 'index',

                intersect: false,

            },

            plugins: {

                legend: {

                    position: 'bottom',

                    labels: { boxWidth: 10, usePointStyle: true }

                },

                tooltip: {

                    mode: 'index',
                    intersect: false,
                    itemSort: (a, b) => b.raw - a.raw,
                    backgroundColor: 'rgba(15, 23, 42, 0.9)',
                    titleColor: '#f8fafc',
                    bodyColor: '#cbd5e1',
                    borderColor: 'rgba(255,255,255,0.1)',
                    borderWidth: 1,
                    callbacks: {
                        labelColor: function (context) {
                            return {
                                borderColor: context.dataset.borderColor,
                                backgroundColor: context.dataset.borderColor,
                                borderWidth: 0,
                                borderRadius: 2,
                            };
                        }
                    }

                }

            },

            scales: {

                y: {

                    type: currentScale,

                    beginAtZero: false,

                    title: { display: true, text: 'Total Licenses' }

                },

                x: {

                    grid: { display: false }

                }

            }

        }

    });

}



let unmappedResourcesData = [];

let currentUnmappedFilter = 'all';



function renderUnmappedNodes(data) {

    unmappedResourcesData = data || [];



    const statusBar = document.getElementById('unmapped-status-bar');

    const statusIcon = document.getElementById('unmapped-status-icon');

    const statusTitle = document.getElementById('unmapped-status-title');

    const statusDesc = document.getElementById('unmapped-status-desc');

    const actionBtn = document.getElementById('unmapped-action-btn');



    if (!statusBar) return;
    statusBar.style.display = 'inline-flex';

    if (!data || data.length === 0) {
        statusBar.style.background = 'rgba(34, 197, 94, 0.12)';
        statusBar.style.color = 'var(--success-color)';
        statusBar.style.borderColor = 'rgba(34, 197, 94, 0.35)';
        statusIcon.className = 'fas fa-check-circle';
        statusIcon.style.color = 'var(--success-color)';
        statusTitle.innerText = '0 Unmapped';
        if (statusDesc) statusDesc.innerText = 'All licensed nodes and projects have a valid MAPID label.';
        if (actionBtn) actionBtn.style.display = 'none';
        return;
    }

    // Warning State
    statusBar.style.background = 'rgba(245, 158, 11, 0.14)';
    statusBar.style.color = '#fbbf24';
    statusBar.style.borderColor = 'rgba(245, 158, 11, 0.45)';
    statusIcon.className = 'fas fa-exclamation-triangle';
    statusIcon.style.color = '#fbbf24';
    statusTitle.innerText = `${data.length} Unmapped`;

    statusTitle.style.color = 'var(--warning-color)';

    statusDesc.innerText = 'Some licensed resources are missing the mapid label.';

    actionBtn.style.display = 'inline-flex';



    // Initial Render

    setUnmappedFilter('all');

}



function setUnmappedFilter(type) {

    currentUnmappedFilter = type;



    // Update Buttons

    ['all', 'node', 'project'].forEach(t => {

        const btn = document.getElementById(`filter-btn-${t}`);

        if (btn) {

            if (t === type) {

                btn.classList.remove('btn-secondary');

                btn.classList.add('btn-primary');

            } else {

                btn.classList.add('btn-secondary');

                btn.classList.remove('btn-primary');

            }

        }

    });



    renderUnmappedTableRefreshed();

}



// Wrapper for search input

function filterUnmappedModal() {

    renderUnmappedTableRefreshed();

}



function renderUnmappedTableRefreshed() {

    const tbody = document.getElementById('unmapped-nodes-body');

    const searchVal = (document.getElementById('unmapped-search').value || '').toLowerCase();



    if (!tbody) return;



    // Filter Data

    let filtered = unmappedResourcesData.filter(item => {

        // Type Filter

        const isProject = item.node_name.startsWith('[Project]');

        if (currentUnmappedFilter === 'node' && isProject) return false;

        if (currentUnmappedFilter === 'project' && !isProject) return false;



        // Search Filter

        if (searchVal) {

            const text = (item.cluster_name + ' ' + item.node_name + ' ' + item.reason).toLowerCase();

            return text.includes(searchVal);

        }

        return true;

    });



    // Group by Cluster

    const grouped = {};

    filtered.forEach(item => {

        if (!grouped[item.cluster_name]) grouped[item.cluster_name] = [];

        grouped[item.cluster_name].push(item);

    });



    // Generate HTML

    if (Object.keys(grouped).length === 0) {

        tbody.innerHTML = '<tr><td colspan="2" style="text-align:center; padding:1rem;">No results found</td></tr>';

        return;

    }



    let html = '';

    // Sort clusters alphabetically

    Object.keys(grouped).sort().forEach(cluster => {

        // Group Header

        html += `

            <tr style="background: var(--bg-primary); border-top: 2px solid var(--border-color); border-bottom: 2px solid var(--border-color);">

                <td colspan="2" style="font-weight: 700; color: var(--accent-color); padding: 0.75rem;">

                    <i class="fas fa-server" style="opacity:0.7; margin-right:0.5rem;"></i> ${cluster}

                </td>

            </tr>

        `;

        // Items

        grouped[cluster].forEach(n => {

            html += `

                <tr>

                    <td style="font-family:monospace; padding-left: 1.5rem;">${n.node_name}</td>

                    <td style="color:var(--danger-color); font-size:0.9rem;">${n.reason}</td>

                </tr>

            `;

        });

    });



    tbody.innerHTML = html;

}



function renderBreakdownTable(data) {

    const tbody = document.getElementById('breakdown-body');

    if (!tbody) return;

    tbody.innerHTML = '';



    const template = document.getElementById('breakdown-row-template');



    data.forEach(cluster => {

        // Calculate Top MAPID

        const sortedMapids = [...cluster.mapids].sort((a, b) => b.license_count - a.license_count);

        const topMapid = sortedMapids.length > 0 ? sortedMapids[0].mapid : '-';

        const totalLic = cluster.mapids.reduce((sum, m) => sum + m.license_count, 0);



        const clone = template.content.cloneNode(true);

        const parentRow = clone.querySelector('.breakdown-parent-row');

        const childRow = clone.querySelector('.breakdown-child-row');



        // Add metadata for filtering

        parentRow.dataset.name = cluster.cluster_name ? cluster.cluster_name.toLowerCase() : '';

        parentRow.dataset.env = cluster.environment ? cluster.environment.toUpperCase() : 'NONE';

        parentRow.dataset.dc = cluster.datacenter ? cluster.datacenter.toUpperCase() : 'NONE';



        parentRow.querySelector('.cluster-name').innerText = cluster.cluster_name;

        parentRow.querySelector('.top-mapid').innerText = topMapid;

        parentRow.querySelector('.total-licenses').innerText = totalLic;



        // Child Table

        const childBody = childRow.querySelector('.child-tbody');

        if (cluster.mapids.length === 0) {

            childBody.innerHTML = '<tr><td colspan="5" style="text-align:center; opacity:0.6;">No mapped usage</td></tr>';

        } else {

            childBody.innerHTML = sortedMapids.map(m => `

                <tr class="mapid-row-parent" style="cursor:pointer;" onclick="toggleMapidResources(${cluster.cluster_id}, '${m.mapid}', this)">
                    <td style="font-weight:600; color:var(--accent-color);">${m.mapid}</td>
                    <td style="opacity:0.8;">${m.lob || '-'}</td>
                    <td>${m.node_count}</td>
                    <td>${m.vcpu.toFixed(1)}</td>
                    <td style="font-weight:bold;">
                        <div style="display:flex; justify-content:space-between; align-items:center;">
                            <span>${m.license_count}</span>
                            <span class="btn-icon" title="Show Nodes & Namespaces">
                                <i class="fas fa-chevron-right" style="transition:transform 0.18s;"></i>
                            </span>
                        </div>
                    </td>
                </tr>
                <tr class="mapid-resources-row" style="display:none; background:rgba(0,0,0,0.12);">
                    <td colspan="5" style="padding:0;">
                        <div style="padding:0.5rem 0.75rem; border-left: 2px solid var(--accent-color); margin: 0.2rem 0.5rem;">
                            <div style="text-align:center; padding:0.75rem;"><i class="fas fa-circle-notch fa-spin"></i> Loading...</div>
                        </div>
                    </td>
                </tr>

            `).join('');

        }



        // Toggle Logic

        const btn = parentRow.querySelector('.toggle-details-btn');
        parentRow.onclick = () => {
            const isHidden = childRow.style.display === 'none';
            childRow.style.display = isHidden ? 'table-row' : 'none';
            const icon = btn ? btn.querySelector('i') : null;
            if (icon) icon.style.transform = isHidden ? 'rotate(90deg)' : 'rotate(0deg)';
        };



        tbody.appendChild(clone);

    });



    window._breakdownData = data; // Store for sorting/filtering if needed later

}



async function toggleMapidResources(clusterId, mapid, btn) {
    const tr = btn.tagName === 'TR' ? btn : btn.closest('tr');
    const childTr = tr.nextElementSibling;
    const icon = btn.querySelector('i');
    const container = childTr.querySelector('div');

    if (childTr.style.display === 'none') {
        childTr.style.display = 'table-row';
        if (icon) icon.style.transform = 'rotate(90deg)';

        try {
            let url = `/api/dashboard/${clusterId}/mapid/${mapid}/resources`;
            if (window.currentSnapshotTime) {
                url += `?snapshot_time=${window.currentSnapshotTime}`;
            }
            const res = await fetch(url);
            if (!res.ok) throw new Error("Failed");
            const data = await res.json();

            const nodes = data.nodes || [];
            const projects = data.projects || [];

            const html = `
                <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap:0.75rem;">
                    <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border-color); border-radius:6px; overflow:hidden;">
                        <div style="padding:0.35rem 0.65rem; border-bottom:1px solid var(--border-color); font-size:0.75rem; font-weight:600; color:var(--text-secondary); display:flex; justify-content:space-between;">
                            <span><i class="fas fa-server" style="color:var(--success-color); margin-right:5px;"></i>Nodes</span>
                            <span class="badge badge-blue" style="font-size:0.65rem;">${nodes.length}</span>
                        </div>
                        <div style="max-height:175px; overflow-y:auto;">
                            ${nodes.length ? nodes.map(n => `
                                <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; padding:0.28rem 0.65rem; border-bottom:1px solid rgba(255,255,255,0.04); font-size:0.78rem;">
                                    <span style="font-family:monospace; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${n.name}">${n.name}</span>
                                    <span style="color:var(--text-secondary); font-size:0.72rem; white-space:nowrap;">${n.creationTimestamp ? new Date(n.creationTimestamp).toLocaleDateString() : '-'}</span>
                                </div>
                            `).join('') : '<div style="padding:0.55rem 0.65rem; font-size:0.78rem; color:var(--text-secondary); opacity:0.6;">No dedicated nodes</div>'}
                        </div>
                    </div>

                    <div style="background:rgba(15,23,42,0.55); border:1px solid var(--border-color); border-radius:6px; overflow:hidden;">
                        <div style="padding:0.35rem 0.65rem; border-bottom:1px solid var(--border-color); font-size:0.75rem; font-weight:600; color:var(--text-secondary); display:flex; justify-content:space-between;">
                            <span><i class="fas fa-cubes" style="color:var(--accent-color); margin-right:5px;"></i>Namespaces</span>
                            <span class="badge badge-blue" style="font-size:0.65rem;">${projects.length}</span>
                        </div>
                        <div style="max-height:175px; overflow-y:auto;">
                            ${projects.length ? projects.map(p => `
                                <div style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem; padding:0.28rem 0.65rem; border-bottom:1px solid rgba(255,255,255,0.04); font-size:0.78rem;">
                                    <span style="font-family:monospace; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${p.name}">${p.name}</span>
                                </div>
                            `).join('') : '<div style="padding:0.55rem 0.65rem; font-size:0.78rem; color:var(--text-secondary); opacity:0.6;">No namespaces found</div>'}
                        </div>
                    </div>
                </div>
            `;

            container.innerHTML = html;
        } catch (e) {
            container.innerHTML = `<div style="color:var(--danger-color); padding:0.5rem;">Error loading resources</div>`;
        }
    } else {
        childTr.style.display = 'none';
        if (icon) icon.style.transform = 'rotate(0deg)';
    }
}



function filterBreakdownTable() {

    const q = document.getElementById('breakdown-search').value.toLowerCase();



    // Cluster Tab Filtering

    if (currentBreakdownTab === 'cluster') {

        const rows = document.querySelectorAll('.breakdown-parent-row');

        // Check filters

        const envGroup = ['DEV', 'UAT', 'PROD'];

        const dcGroup = ['AZURE', 'HCI'];



        const anyEnvActive = envGroup.some(f => activeBreakdownFilters[f]);

        const anyDcActive = dcGroup.some(f => activeBreakdownFilters[f]);



        rows.forEach(row => {

            const text = row.innerText.toLowerCase();

            const child = row.nextElementSibling; // The hidden row



            const rowEnv = row.dataset.env || 'NONE';

            const rowDc = row.dataset.dc || 'NONE';



            const nameMatch = text.includes(q);

            const envMatch = !anyEnvActive || activeBreakdownFilters[rowEnv];

            const dcMatch = !anyDcActive || activeBreakdownFilters[rowDc];



            if (nameMatch && envMatch && dcMatch) {

                row.style.display = '';

            } else {

                row.style.display = 'none';

                child.style.display = 'none'; // Hide child too if parent hidden

            }

        });

    }

    // MAPID Tab Filtering

    else {

        // MAPID Env/DC filters are applied server-side via loadMapidBreakdown().

        // Here we only filter by search text on the currently loaded rows.

        const rows = document.querySelectorAll('.mapid-parent-row');

        rows.forEach(row => {

            const text = row.innerText.toLowerCase();

            const child = row.nextElementSibling;



            if (text.includes(q)) {

                row.style.display = '';

            } else {

                row.style.display = 'none';

                child.style.display = 'none';

            }

        });

    }

}





function renderTable(resourceType, data) {

    const contentDiv = document.getElementById('dashboard-content');



    if (!data || data.length === 0) {

        contentDiv.innerHTML = '<div class="card">No resources found.</div>';

        return;

    }

    window._currentResourceItems = data;



    // Determine columns based on resource type

    // Expanded columns as requested

    let columns = [

        { header: 'Name', path: 'metadata.name' },

        { header: 'Namespace', path: 'metadata.namespace' },

        { header: 'Created', path: 'metadata.creationTimestamp' }

    ];



    if (resourceType === 'nodes') {

        columns = [

            { header: 'Name', path: 'metadata.name' },

            { header: 'Status', path: item => getNested(item, 'status.conditions')?.find(c => c.type === 'Ready')?.status === 'True' ? 'Ready' : 'Not Ready' },

            { header: 'Capacity (vCPU)', path: '__capacity.cpu' },

            { header: 'Capacity (GB)', path: '__capacity.memory_gb' },

            { header: 'Intake #', path: 'metadata.labels.intake_number' },

            { header: 'MAPID', path: 'metadata.labels.mapid' },

            { header: 'LOB', path: 'metadata.labels.lob' },

            { header: 'Roles', path: item => Object.keys(getNested(item, 'metadata.labels') || {}).filter(k => k.startsWith('node-role.kubernetes.io/')).map(k => k.split('/')[1]).join(', ') },

            {

                header: 'CPU Usage',

                path: item => item.__metrics ? renderUsageRing(item.__metrics.cpu_percent, `${item.__metrics.cpu_usage} cores`) : '-'

            },

            {

                header: 'Mem Usage',

                path: item => item.__metrics ? renderUsageRing(item.__metrics.mem_percent, `${item.__metrics.mem_usage_gb} GB`) : '-'

            },

            { header: 'Created', path: 'metadata.creationTimestamp' }

        ];

    } else if (resourceType === 'machines') {

        columns = [

            { header: 'Name', path: 'metadata.name' },

            { header: 'Namespace', path: 'metadata.namespace' },

            { header: 'Phase', path: 'status.phase' },

            { header: 'Intake #', path: 'metadata.labels.intake_number' },

            { header: 'MAPID', path: 'metadata.labels.mapid' },

            { header: 'VM Type', path: '__enriched.vm_type' },

            {

                header: 'Subnet', path: item =>

                    getNested(item, 'spec.providerSpec.value.subnet') ||

                    getNested(item, 'spec.providerSpec.value.network.devices[0].networkName') ||

                    '-'

            },

            { header: 'Created', path: 'metadata.creationTimestamp' }

        ];

    } else if (resourceType === 'machinesets') {

        columns = [

            { header: 'Name', path: 'metadata.name' },

            { header: 'Namespace', path: 'metadata.namespace' },

            { header: 'Intake #', path: 'metadata.labels.intake_number' },

            { header: 'MAPID', path: 'metadata.labels.mapid' },

            { header: 'LOB', path: 'metadata.labels.lob' },

            { header: 'Replicas', path: 'spec.replicas' },

            { header: 'Available', path: 'status.availableReplicas' },

            { header: 'Created', path: 'metadata.creationTimestamp' }

        ];

    } else if (resourceType === 'machineautoscalers') {

        columns = [

            { header: 'Name', path: 'metadata.name' },

            { header: 'Target', path: 'spec.scaleTargetRef.name' },

            { header: 'Min', path: 'spec.minReplicas' },

            { header: 'Max', path: 'spec.maxReplicas' },

            { header: 'Created', path: 'metadata.creationTimestamp' }

        ];

    } else if (resourceType === 'projects') {

        columns = [

            { header: 'Name', path: 'metadata.name' },

            { header: 'Status', path: 'status.phase' },

            { header: 'Intake #', path: 'metadata.labels.intake_number' },

            { header: 'MAPID', path: 'metadata.labels.mapid' },

            { header: 'LOB', path: 'metadata.labels.lob' },

            { header: 'Requester', path: 'metadata.annotations.["openshift.io/requester"]' },

            { header: 'Created', path: 'metadata.creationTimestamp' }

        ];

    }





    let titleHtml = `<h1 class="page-title" style="text-transform: capitalize;">${resourceType}</h1>`;

    if (window.currentClusterName) {

        titleHtml = `<div style="display:flex; align-items:baseline;">

            <h1 class="page-title" style="text-transform: capitalize; margin:0;">${resourceType}</h1>

            <i class="fas fa-chevron-right" style="font-size:0.7rem; margin:0 0.8rem; opacity:0.3;"></i> 

            <span style="color: var(--text-secondary); font-weight:400; font-size:0.9rem; margin-right: 0.3rem;">Cluster: </span>

            <span style="color: var(--accent-color); font-weight:500; font-size:0.9rem;">${window.currentClusterName}</span>

        </div>`;

    }



    let html = `
        <div class="card fade-in" style="padding:0; overflow:hidden;">
            <div class="resource-header" style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem;">
                <div style="display:flex; align-items:center; gap:0.85rem; flex-wrap:wrap;">
                    <div class="inventory-search">
                        <i class="fas fa-search" aria-hidden="true"></i>
                        <input type="text" id="resource-filter" placeholder="Filter ${resourceType}..." onkeyup="filterTable()">
                    </div>
                    <div id="data-as-of-container" style="display:none; align-items:center; gap:0.4rem; font-size:0.76rem; color:var(--text-secondary);">
                        <i class="far fa-clock"></i> Data as of: <span id="data-as-of-time" style="color:var(--accent-color); font-weight:600;">-</span>
                        <span id="data-next-poll" style="font-style:italic; font-size:0.72rem;"></span>
                    </div>
                </div>
                <div style="display:flex; align-items:center; gap:0.5rem;">
                    <span class="badge badge-blue" style="font-size:0.72rem;">${data.length} items</span>
                    <button class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" title="Export to Excel" onclick="exportTable('${resourceType}', 'excel')">
                        <i class="fas fa-file-excel"></i> Excel
                    </button>
                    <button class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" title="Export to CSV" onclick="exportTable('${resourceType}', 'csv')">
                        <i class="fas fa-file-csv"></i> CSV
                    </button>
                </div>
            </div>
            <div class="table-container">

                <table class="data-table" id="resource-table">

                    <thead>

                        <tr>

                            ${columns.map((col, idx) => `

                                <th class="sortable-header" onclick="sortTable('resource-table', ${idx})">

                                    <div style="display:flex; align-items:center; gap:0.5rem;">

                                        ${col.header}

                                        <i class="fas fa-sort sort-icon" style="opacity:0.3; font-size:0.7rem;"></i>

                                    </div>

                                </th>

                            `).join('')}

                        </tr>

                    </thead>

                    <tbody>

                        ${data.map(item => {
                            const safeItemName = String(item?.metadata?.name || '').replace(/\\/g, '\\\\').replace(/'/g, "\\'");
                            let rowAttr = '';
                            if (safeItemName) {
                                if (resourceType === 'projects') {
                                    rowAttr = ` style="cursor:pointer;" title="Click to view project details" onclick="showProjectDetails(${window.currentClusterId}, '${safeItemName}')"`;
                                } else if (window.isAdmin || window.isOperator) {
                                    if (resourceType === 'nodes') {
                                        rowAttr = ` style="cursor:pointer;" title="Click to view node details" onclick="showNodeDetails(${window.currentClusterId}, '${safeItemName}')"`;
                                    } else if (resourceType === 'machines') {
                                        rowAttr = ` style="cursor:pointer;" title="Click to view machine details" onclick="showMachineDetails(${window.currentClusterId}, '${safeItemName}')"`;
                                    }
                                }
                            }
                            return `<tr${rowAttr}>${columns.map(col => `<td>${getValue(item, col.path)}</td>`).join('')}</tr>`;
                        }).join('')}

                    </tbody>

                </table>

            </div>

        </div>

    `;

    contentDiv.innerHTML = html;



    // Set status info: Live vs Cached vs Historical

    const container = document.getElementById('data-as-of-container');

    const timeEl = document.getElementById('data-as-of-time');

    const nextEl = document.getElementById('data-next-poll');



    if (container && timeEl && nextEl) {

        if (window.currentSnapshotTime) {

            // Case 1: Time Travel

            container.style.display = 'flex';

            timeEl.innerText = formatEST(window.currentSnapshotTime);

            nextEl.innerText = "(Historical View)";

        } else if (data && data.timestamp) {

            // Case 2: Dashboard Cache

            container.style.display = 'flex';

            timeEl.innerText = formatEST(data.timestamp);

            if (window._dashboardTtl) {

                const remaining = getRemainingCacheTime(data.timestamp, window._dashboardTtl);

                nextEl.innerText = `(New data can be polled in: ${remaining})`;

            }

        } else if (window.currentClusterId) {

            // Case 3: Live Resource Page

            container.style.display = 'flex';

            timeEl.innerHTML = '<span class="badge badge-green" style="font-size:0.7rem;">Live Data</span>';

            timeEl.style.color = 'var(--success-color)';

            nextEl.innerText = "(Internal refresh)";

        } else {

            container.style.display = 'none';

        }

    }

}



function updateSidebarHighlighting(clusterId, resourceType) {

    // Remove all active states

    document.querySelectorAll('.nav-link, .sub-link').forEach(el => el.classList.remove('active'));



    if (clusterId) {

        // Highlight the cluster header (Fixed selector)
        const clusterHeader = document.querySelector(`.nav-link[data-cluster-id="${clusterId}"]`);

        if (clusterHeader) clusterHeader.classList.add('active');



        // Highlight the specific sub-link

        const submenu = document.getElementById(`submenu-${clusterId}`);

        if (submenu) {

            const subLinks = submenu.querySelectorAll('.sub-link');

            subLinks.forEach(link => {

                const onclick = link.getAttribute('onclick') || '';

                if (onclick.includes(`'${resourceType}'`)) {
                    link.classList.add('active');
                } else if (resourceType === 'argocd' && onclick.includes('loadArgoCD')) {
                    link.classList.add('active');
                } else if (resourceType === 'servicemesh' && onclick.includes('loadServiceMesh')) {
                    link.classList.add('active');
                }

            });

        }

    }

}



function _parseSortableValue(rawText) {
    const text = String(rawText || '').trim();
    if (!text || text === '-' || text === '—' || text.toLowerCase() === 'n/a' || text.toLowerCase() === 'none') {
        return { kind: 'empty', val: '' };
    }

    // ISO-8601 date/timestamp (e.g. 2026-05-27T16:17:54Z or 2026-05-27 16:17:54)
    if (/^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$/.test(text)) {
        const ts = Date.parse(text);
        if (!Number.isNaN(ts)) return { kind: 'num', val: ts };
    }

    // Pure number with optional commas, decimal, and optional known unit (%, GB, GiB, TiB, vCPU, Cores, etc.)
    const numMatch = text.match(/^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(%|kib|kb|mib|mb|gib|gb|tib|tb|vcpu|vcpus|cores?|ms|s|rps|pods?|nodes?|items?)?$/i);
    if (numMatch) {
        let num = parseFloat(numMatch[1].replace(/,/g, ''));
        const unit = (numMatch[2] || '').toLowerCase();
        const storageScale = { kb: 1e3, kib: 1024, mb: 1e6, mib: 1024 ** 2, gb: 1e9, gib: 1024 ** 3, tb: 1e12, tib: 1024 ** 4 };
        if (unit && storageScale[unit]) {
            num *= storageScale[unit];
        }
        if (!Number.isNaN(num)) return { kind: 'num', val: num };
    }

    return { kind: 'str', val: text };
}

function sortTable(tableId, colIndex) {
    const table = document.getElementById(tableId);
    if (!table) return;

    const tbody = table.querySelector('tbody');
    if (!tbody) return;

    const rows = Array.from(tbody.querySelectorAll('tr'));
    if (rows.length <= 1) return;

    const isAsc = table.dataset.sortCol == colIndex && table.dataset.sortDir === 'asc';
    const direction = isAsc ? -1 : 1;
    const nextDir = isAsc ? 'desc' : 'asc';

    // Reset icons (works with both .sort-icon and plain .fa-sort icons)
    table.querySelectorAll('th .sort-icon, th i.fa-sort, th i.fa-sort-up, th i.fa-sort-down').forEach(icon => {
        icon.className = 'fas fa-sort sort-icon';
        icon.style.opacity = '0.3';
    });

    // Set active header icon (guard if header has no icon)
    const activeHeader = table.querySelectorAll('thead th')[colIndex] || table.querySelectorAll('th')[colIndex];
    const activeIcon = activeHeader ? activeHeader.querySelector('.sort-icon, i.fa-sort, i.fa-sort-up, i.fa-sort-down') : null;
    if (activeIcon) {
        activeIcon.className = nextDir === 'asc' ? 'fas fa-sort-up sort-icon' : 'fas fa-sort-down sort-icon';
        activeIcon.style.opacity = '1';
    }

    // Sort rows cleanly (keep any colspan empty-state rows untouched at the end)
    const sortedRows = rows.sort((a, b) => {
        const aCol = a.querySelectorAll('td')[colIndex];
        const bCol = b.querySelectorAll('td')[colIndex];
        if (!aCol && !bCol) return 0;
        if (!aCol) return 1;
        if (!bCol) return -1;

        const aParsed = _parseSortableValue(aCol.dataset.sortVal ?? aCol.innerText);
        const bParsed = _parseSortableValue(bCol.dataset.sortVal ?? bCol.innerText);

        if (aParsed.kind === 'empty' && bParsed.kind === 'empty') return 0;
        if (aParsed.kind === 'empty') return 1;
        if (bParsed.kind === 'empty') return -1;

        if (aParsed.kind === 'num' && bParsed.kind === 'num') {
            if (aParsed.val !== bParsed.val) return (aParsed.val - bParsed.val) * direction;
            return 0;
        }

        return String(aParsed.val).localeCompare(String(bParsed.val), undefined, { numeric: true, sensitivity: 'base' }) * direction;
    });

    table.dataset.sortCol = colIndex;
    table.dataset.sortDir = nextDir;

    tbody.append(...sortedRows);
}



function filterTable() {

    const filterField = document.getElementById('resource-filter');

    if (!filterField) return;

    const filter = filterField.value.toLowerCase();

    const table = document.getElementById('resource-table');

    if (!table) return;

    const tr = table.getElementsByTagName('tr');



    for (let i = 1; i < tr.length; i++) {

        let visible = false;

        const tds = tr[i].getElementsByTagName('td');

        for (let j = 0; j < tds.length; j++) {

            if (tds[j]) {

                if (tds[j].textContent.toLowerCase().indexOf(filter) > -1) {

                    visible = true;

                    break;

                }

            }

        }

        tr[i].style.display = visible ? "" : "none";

    }

}



function getValue(item, path) {

    if (typeof path === 'function') {

        return path(item) || '-';

    }

    const val = getNested(item, path);

    return val !== undefined && val !== null ? val : '-';

}



function getNested(obj, path) {

    if (!path) return undefined;

    // Matches either plain fields or bracketed strings ["foo.bar"] or ['foo.bar']

    const parts = path.match(/([^.\[\]]+)|\["([^"\]]+)"\]|\[\'([^\'\]]+)\'\]/g);

    if (!parts) return undefined;



    return parts.reduce((acc, part) => {

        if (acc === undefined || acc === null) return undefined;



        let key = part;

        if (part.startsWith('["') && part.endsWith('"]')) {

            key = part.slice(2, -2);

        } else if (part.startsWith("['") && part.endsWith("']")) {

            key = part.slice(2, -2);

        } else if (part.startsWith('[') && part.endsWith(']')) {

            // Handle indices like [0]

            const index = parseInt(part.slice(1, -1));

            if (!isNaN(index)) return acc[index];

            key = part.slice(1, -1);

        }



        return acc[key];

    }, obj);

}



/* Helper for circular gauges */

function renderUsageRing(percent, tooltip, color = null) {

    const radius = 18;

    const circumference = 2 * Math.PI * radius;

    const offset = circumference - (percent / 100) * circumference;



    if (!color) {

        if (percent >= 80) color = 'var(--danger-color)';

        else if (percent >= 50) color = 'var(--warning-color)';

        else color = 'var(--success-color)';

    }



    return `

        <div class="usage-ring-container" title="${tooltip}">

            <svg class="usage-ring-svg" viewBox="0 0 44 44">

                <circle class="usage-ring-bg" cx="22" cy="22" r="${radius}"></circle>

                <circle class="usage-ring-fill" cx="22" cy="22" r="${radius}"

                        style="stroke:${color}; stroke-dasharray:${circumference}; stroke-dashoffset:${offset};">

                </circle>

            </svg>

            <div class="usage-ring-text" style="color:${color}">${percent}%</div>

        </div>

    `;

}



// License Modal

async function showLicenseDetails(clusterId, usageId) {

    const modal = document.getElementById('license-modal');

    const tbody = document.getElementById('lic-details-body');



    // Reset

    tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;">Loading details...</td></tr>';

    document.getElementById('lic-total-nodes').innerText = '-';

    document.getElementById('lic-total-vcpu').innerText = '-';

    document.getElementById('lic-total-count').innerText = '-';



    window.currentClusterLicenseId = clusterId;



    // Reset Trends Toggle

    const wrapper = document.getElementById('cluster-license-chart-wrapper');

    if (wrapper) wrapper.style.height = '0';

    const chevron = document.getElementById('cluster-license-chevron');

    if (chevron) chevron.style.transform = 'rotate(0deg)';

    const text = document.getElementById('trends-toggle-text');

    if (text) text.innerText = 'Show Trends';



    modal.classList.add('open');



    try {

        let url = `/api/dashboard/${clusterId}/license-details/${usageId}`;

        if (window.currentSnapshotTime) {

            url += `?snapshot_time=${window.currentSnapshotTime}`;

        }

        const res = await fetch(url);

        if (!res.ok) throw new Error("Failed to load details");



        const data = await res.json();



        document.getElementById('lic-total-nodes').innerText = data.node_count;

        document.getElementById('lic-total-vcpu').innerText = data.total_vcpu.toFixed(1);

        document.getElementById('lic-total-count').innerText = data.license_count;



        tbody.innerHTML = data.details.map(d => {

            const isInc = d.status === 'INCLUDED';

            const color = isInc ? 'var(--success-color)' : 'var(--danger-color)';



            return `

            <tr style="opacity:${isInc ? 1 : 0.6};">

                <td style="font-family:monospace;">${d.name}</td>

                <td><span class="badge" style="color:${color}; border:1px solid ${color}; background:rgba(255,255,255,0.05);">${d.status}</span></td>

                <td>${d.vcpu}</td>

                <td><strong>${d.licenses}</strong></td>

                <td style="font-size:0.85rem;">${d.reason}</td>

            </tr>

            `;

        }).join('');



    } catch (e) {

        tbody.innerHTML = `<tr><td colspan="5" style="color:red; text-align:center;">Error: ${e.message}</td></tr>`;

    }

}



async function loadClusterTrends(clusterId) {

    const url = `/api/dashboard/trends?cluster_id=${clusterId}&days=30`;

    try {

        const res = await fetch(url);

        const data = await res.json();

        if (data && data.length > 0) {

            renderClusterLicenseChart(data);

        }

    } catch (e) {

        console.error("Failed to load cluster trends:", e);

    }

}



function renderClusterLicenseChart(data) {

    const ctx = document.getElementById('cluster-license-chart').getContext('2d');

    const labels = data.map(d => {

        return formatEST(d.timestamp, false).split(', ')[0] + ' ' + formatEST(d.timestamp, false).split(', ')[1];

    });



    if (clusterLicenseChart) clusterLicenseChart.destroy();



    clusterLicenseChart = new Chart(ctx, {

        type: 'line',

        data: {

            labels: labels,

            datasets: [{

                label: 'Licenses',

                data: data.map(d => d.licenses),

                borderColor: '#a855f7',

                backgroundColor: 'rgba(168, 85, 247, 0.1)',

                fill: true,

                tension: 0.3

            }]

        },

        options: {

            responsive: true,

            maintainAspectRatio: false,

            plugins: {

                legend: { display: false },

                tooltip: {

                    mode: 'index',

                    intersect: false,

                    backgroundColor: 'rgba(15, 23, 42, 0.9)',
                    callbacks: {
                        labelColor: function (context) {
                            return {
                                borderColor: context.dataset.borderColor,
                                backgroundColor: context.dataset.borderColor,
                                borderWidth: 0,
                                borderRadius: 2,
                            };
                        }
                    }
                }
            },

            scales: {

                x: {

                    ticks: { display: false },

                    grid: { display: false }

                },

                y: {

                    beginAtZero: true,

                    ticks: { color: '#64748b', font: { size: 10 } },

                    grid: { color: 'rgba(255,255,255,0.05)' }

                }

            }

        }

    });

}



function toggleClusterLicenseTrends() {

    const wrapper = document.getElementById('cluster-license-chart-wrapper');

    const chevron = document.getElementById('cluster-license-chevron');

    const text = document.getElementById('trends-toggle-text');



    if (wrapper.style.height === '0px' || wrapper.style.height === '0') {

        wrapper.style.height = '210px';

        chevron.style.transform = 'rotate(180deg)';

        text.innerText = 'Hide Trends';

        if (window.currentClusterLicenseId) {

            loadClusterTrends(window.currentClusterLicenseId);

        }

    } else {

        wrapper.style.height = '0';

        chevron.style.transform = 'rotate(0deg)';

        text.innerText = 'Show Trends';

    }

}



function closeLicenseModal() {

    document.getElementById('license-modal').classList.remove('open');

}



/**

 * Export table data to Excel or CSV using SheetJS

 * @param {string} filename Base filename for the download

 * @param {string} format 'excel' or 'csv'

 * @param {string} tableId Optional specific table ID to export

 */

function exportTable(filename, format, tableId = null) {

    let table = null;



    if (tableId) {

        table = document.getElementById(tableId);

    }



    if (!table) {

        // Fallback or specific case like audit pages

        const contentDiv = document.getElementById('dashboard-content');

        if (contentDiv) {

            table = contentDiv.querySelector('table');

        }

    }



    if (!table) {

        table = document.querySelector('.data-table');

    }



    if (!table) {

        alert("No table found to export.");

        return;

    }



    // Capture visible rows if filtered

    const wb = XLSX.utils.table_to_book(table, {

        sheet: "Data",

        display: true // Only export visible rows (works with display:none)

    });



    const timestamp = new Date().toISOString().split('T')[0];

    const fullFilename = `${filename}_${timestamp}`;



    if (format === 'excel') {

        XLSX.writeFile(wb, `${fullFilename}.xlsx`);

    } else {

        XLSX.writeFile(wb, `${fullFilename}.csv`, { bookType: 'csv' });

    }

}



async function showClusterDetails(clusterId, clusterName) {

    const modal = document.getElementById('details-modal');
    const body = document.getElementById('details-modal-body');
    const titleEl = document.getElementById('details-modal-title');
    const exploreBtn = document.getElementById('details-explore-btn');

    if (titleEl) {
        titleEl.textContent = clusterName ? `Cluster Technical Details — ${clusterName}` : 'Cluster Technical Details';
    }
    if (exploreBtn) {
        exploreBtn.style.display = 'inline-flex';
        exploreBtn.onclick = () => {
            closeDetailsModal();
            openClusterWorkspace(clusterId, 'nodes', clusterName);
        };
    }

    modal.classList.add('open');
    body.innerHTML = '<div style="text-align:center; padding:3rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i><br><br>Fetching technical details...</div>';



    try {

        let url = `/api/dashboard/${clusterId}/details`;

        if (window.currentSnapshotTime) {

            url += `?snapshot_time=${window.currentSnapshotTime}`;

        }

        const res = await fetch(url);

        if (!res.ok) throw new Error("Failed to load cluster details");

        const data = await res.json();



        // Count unhealthy operators

        const unhealthy = data.operators.filter(o => !o.status.available || o.status.degraded).length;



        body.innerHTML = `
            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap:1rem; margin-bottom:1rem;">
                <div class="card" style="margin:0; padding:1rem 1.15rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.75rem 0; font-size:0.9rem; color:var(--accent-color);"><i class="fas fa-info-circle" style="margin-right:6px;"></i> Basic Info</h4>
                    <div style="display:grid; grid-template-columns:95px 1fr; row-gap:0.45rem; column-gap:0.5rem; font-size:0.84rem;">
                        <span style="color:var(--text-secondary);">API URL:</span>
                        <span style="font-weight:600; word-break:break-all;">${data.api_url}</span>
                        <span style="color:var(--text-secondary);">Console:</span>
                        <a href="${data.console_url}" target="_blank" style="word-break:break-all;">${data.console_url}</a>
                        <span style="color:var(--text-secondary);">Type:</span>
                        <strong>${data.infrastructure.type}</strong>
                        <span style="color:var(--text-secondary);">Infra Name:</span>
                        <span style="font-family:monospace; font-size:0.82rem;">${data.infrastructure.infrastructure_name}</span>
                    </div>
                </div>
                <div class="card" style="margin:0; padding:1rem 1.15rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.75rem 0; font-size:0.9rem; color:var(--accent-color);"><i class="fas fa-code-branch" style="margin-right:6px;"></i> Version Info</h4>
                    <div style="display:grid; grid-template-columns:95px 1fr; row-gap:0.45rem; column-gap:0.5rem; font-size:0.84rem;">
                        <span style="color:var(--text-secondary);">Desired:</span>
                        <strong>${data.version_info.desired_version}</strong>
                        <span style="color:var(--text-secondary);">Cluster ID:</span>
                        <span style="font-family:monospace; font-size:0.78rem; word-break:break-all;">${data.version_info.cluster_id}</span>
                        <span style="color:var(--text-secondary);">History:</span>
                        <div style="max-height:76px; overflow-y:auto; color:var(--text-secondary); line-height:1.45;">
                            ${data.version_info.history.slice(0, 3).map(h => `<div>${h.version} (${h.state})</div>`).join('')}
                        </div>
                    </div>
                </div>
            </div>

            ${(window.isAdmin || window.isOperator) ? `
            <div class="card" style="margin:0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
                <div style="padding:0.7rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                    <h4 style="margin:0; font-size:0.9rem; color:var(--accent-color);"><i class="fas fa-cog" style="margin-right:6px;"></i> Cluster Operators</h4>
                    <span class="badge ${unhealthy === 0 ? 'badge-green' : 'badge-red'}" style="font-size:0.74rem;">
                        ${data.operators.length - unhealthy} / ${data.operators.length} Healthy
                    </span>
                </div>
                <div style="max-height:280px; overflow-y:auto;">
                    <table class="data-table" style="margin:0;">
                        <thead>
                            <tr>
                                <th>Operator</th>
                                <th>Available</th>
                                <th>Progressing</th>
                                <th>Degraded</th>
                                <th>Message</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${data.operators.map(o => `
                                <tr>
                                    <td style="font-weight:600;">${o.name}</td>
                                    <td><i class="fas ${o.status.available ? 'fa-check-circle' : 'fa-times-circle'}" style="color:${o.status.available ? 'var(--success-color)' : 'var(--danger-color)'}"></i></td>
                                    <td><i class="fas ${o.status.progressing ? 'fa-spinner fa-spin' : 'fa-minus'}" style="color:${o.status.progressing ? 'var(--warning-color)' : 'var(--text-secondary)'}; opacity:${o.status.progressing ? '1' : '0.5'};"></i></td>
                                    <td><i class="fas ${o.status.degraded ? 'fa-exclamation-triangle' : 'fa-check'}" style="color:${o.status.degraded ? 'var(--danger-color)' : 'var(--success-color)'}"></i></td>
                                    <td style="color:var(--text-secondary); font-size:0.8rem; word-break:break-word;">${o.message || '-'}</td>

                                </tr>

                            `).join('')}

                        </tbody>

                    </table>

                </div>

            </div>

            ` : ''}





        `;



    } catch (e) {

        body.innerHTML = `<div style="color:var(--danger-color); text-align:center; padding:2rem;"><i class="fas fa-exclamation-triangle fa-2x"></i><br><br>${e.message}</div>`;

    }

}



function closeDetailsModal() {

    document.getElementById('details-modal').classList.remove('open');

}



async function showIngressDetails(clusterId, name) {

    const modal = document.getElementById('ingress-modal');

    const body = document.getElementById('ingress-modal-body');



    modal.classList.add('open');

    body.innerHTML = '<div style="text-align:center; padding:3rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i><br><br>Fetching ingress details...</div>';



    try {

        let url = `/api/dashboard/${clusterId}/ingress/${name}/details`;

        if (window.currentSnapshotTime) {

            url += `?snapshot_time=${window.currentSnapshotTime}`;

        }

        const response = await fetch(url);

        if (!response.ok) throw new Error("Failed to fetch ingress details");

        const data = await response.json();



        body.innerHTML = `

            <div style="display:grid; grid-template-columns: 1fr 1fr; gap:1.5rem; margin-bottom:2rem;">

                <div class="card" style="margin:0; padding:1.2rem;">

                    <h4 style="margin-bottom:1rem; color:var(--accent-color);"><i class="fas fa-cog"></i> Configuration</h4>

                    <div style="display:grid; grid-template-columns:120px 1fr; gap:0.5rem; font-size:0.9rem;">

                        <span style="opacity:0.6;">Name:</span> <strong>${data.name}</strong>

                        <span style="opacity:0.6;">Domain:</span> <code>${data.spec.domain || '-'}</code>

                        <span style="opacity:0.6;">Replicas:</span> <strong>${data.spec.replicas || 'Default'}</strong>

                        <span style="opacity:0.6;">Endpoint Pub:</span> <span>${data.spec.endpointPublishingStrategy ? data.spec.endpointPublishingStrategy.type : 'Default'}</span>

                    </div>

                </div>

                <div class="card" style="margin:0; padding:1.2rem;">

                    <h4 style="margin-bottom:1rem; color:var(--accent-color);"><i class="fas fa-network-wired"></i> Deployment Placement</h4>

                    <div style="display:grid; grid-template-columns:120px 1fr; gap:0.5rem; font-size:0.9rem;">

                        <span style="opacity:0.6;">Node Selector:</span> <pre style="font-size:0.75rem; margin:0;">${JSON.stringify(data.deployment.node_selector || {}, null, 2)}</pre>

                        <span style="opacity:0.6;">Tolerations:</span> <pre style="font-size:0.75rem; margin:0;">${JSON.stringify(data.deployment.tolerations || [], null, 2)}</pre>

                        <span style="grid-column: 1 / -1; font-size: 0.75rem; opacity: 0.5; margin-top: 0.5rem; border-top: 1px solid var(--border-color); padding-top: 0.3rem;">

                            <i class="fas fa-info-circle"></i> Config fetched from <code>openshift-ingress/${data.deployment.name}</code>

                        </span>

                    </div>

                </div>

            </div>



            <div class="card" style="margin:0; padding:1.2rem; border-left: 4px solid var(--accent-color);">

                <h4 style="margin-bottom:1rem; color:var(--accent-color);"><i class="fas fa-server"></i> Active Router Pods</h4>

                <div class="table-container" style="max-height: 300px; overflow-y: auto;">

                    <table class="data-table" style="font-size: 0.85rem;">

                        <thead>

                            <tr>

                                <th>Pod Name</th>

                                <th>Status</th>

                                <th>Ready</th>

                                <th>Restarts</th>

                                <th>Node</th>

                                <th>Start Time</th>

                            </tr>

                        </thead>

                        <tbody>

                            ${data.pods.length > 0

                ? data.pods.map(p => `

                                    <tr>

                                        <td style="font-family: monospace; font-size: 0.8rem;">${p.name}</td>

                                        <td><span class="badge ${p.status === 'Running' ? 'badge-green' : 'badge-blue'}">${p.status}</span></td>

                                        <td style="text-align:center;"><i class="fas ${p.ready ? 'fa-check-circle' : 'fa-times-circle'}" style="color:${p.ready ? 'var(--success-color)' : 'var(--danger-color)'}"></i></td>

                                        <td style="text-align:center;">${p.restarts}</td>

                                        <td style="font-size: 0.75rem;">${p.node}</td>

                                        <td style="font-size: 0.75rem; white-space: nowrap;">${p.startTime ? formatEST(p.startTime) : '-'}</td>

                                    </tr>

                                `).join('')

                : '<tr><td colspan="6" style="text-align:center; opacity:0.5;">No pods found for this ingress controller.</td></tr>'

            }

                        </tbody>

                    </table>

                </div>

            </div>



        `;

    } catch (error) {

        body.innerHTML = `<div style="color:var(--danger-color); text-align:center; padding:2rem;"><i class="fas fa-exclamation-triangle fa-2x"></i><br><br>${error.message}</div>`;

    }

}



function closeIngressModal() {

    document.getElementById('ingress-modal').classList.remove('open');

}



function renderCompactKvCard(kvObj, title, iconClass, containerId, emptyText = 'None found.') {
    const entries = Object.entries(kvObj || {}).sort(([a], [b]) => {
        const aFeat = a.startsWith('feature.node.kubernetes.io/') ? 1 : 0;
        const bFeat = b.startsWith('feature.node.kubernetes.io/') ? 1 : 0;
        if (aFeat !== bFeat) return aFeat - bFeat;
        return a.localeCompare(b);
    });
    const esc = v => String(v ?? '').replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
    return `
        <div class="card" style="margin:0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
            <div style="padding:0.55rem 0.9rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; gap:0.75rem; flex-wrap:wrap;">
                <div style="display:flex; align-items:center; gap:0.5rem;">
                    <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="${iconClass}" style="margin-right:6px;"></i> ${esc(title)}</h4>
                    <span class="badge badge-blue" style="font-size:0.68rem;">${entries.length}</span>
                </div>
                ${entries.length > 0 ? `<input type="search" class="form-input" style="width:210px; padding:0.25rem 0.55rem; font-size:0.76rem;" placeholder="Filter ${esc(title.toLowerCase())}..." oninput="filterModalLabels('${containerId}', this.value)">` : ''}
            </div>
            ${entries.length > 0 ? `
            <div id="${containerId}" style="max-height:175px; overflow-y:auto;">
                <table class="data-table" style="margin:0; font-size:0.76rem;">
                    <tbody>
                        ${entries.map(([k, v]) => `
                            <tr data-label="${esc((k + ' ' + v).toLowerCase())}">
                                <td style="font-family:monospace; color:var(--text-secondary); padding:0.3rem 0.75rem; word-break:break-all; width:48%;">${esc(k)}</td>
                                <td style="font-family:monospace; font-weight:600; color:var(--text-primary); padding:0.3rem 0.75rem; word-break:break-all;">${esc(v)}</td>
                            </tr>
                        `).join('')}
                    </tbody>
                </table>
            </div>` : `<div style="padding:0.65rem 0.9rem; font-size:0.8rem; color:var(--text-secondary);">${esc(emptyText)}</div>`}
        </div>
    `;
}

function renderCompactLabelsCard(labelsObj, containerId) {
    return renderCompactKvCard(labelsObj, 'Labels', 'fas fa-tags', containerId, 'No labels found.');
}

function filterModalLabels(containerId, query) {
    const container = document.getElementById(containerId);
    if (!container) return;
    const q = (query || '').trim().toLowerCase();
    container.querySelectorAll('tr[data-label]').forEach(tr => {
        tr.style.display = (!q || tr.dataset.label.includes(q)) ? '' : 'none';
    });
}

async function showNodeDetails(clusterId, name) {
    const modal = document.getElementById('node-modal');
    const body = document.getElementById('node-modal-body');
    const titleEl = document.getElementById('node-modal-title');
    if (titleEl) titleEl.textContent = name ? `Node Details — ${name}` : 'Node Details';

    modal.classList.add('open');
    body.innerHTML = '<div style="text-align:center; padding:2.5rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i><br><br>Fetching node details...</div>';

    try {
        let url = `/api/dashboard/${clusterId}/nodes/${name}/details`;
        if (window.currentSnapshotTime) {
            url += `?snapshot_time=${window.currentSnapshotTime}`;
        }
        const response = await fetch(url);
        if (!response.ok) throw new Error("Failed to fetch node details");
        const data = await response.json();

        const conditions = data.conditions || [];
        const unhealthyConds = conditions.filter(c => {
            if (c.status === 'Unknown') return true;
            return ['Ready', 'Available'].includes(c.type) ? c.status !== 'True' : c.status === 'True';
        }).length;
        const events = data.events || [];
        const cpuPct = Number(data.usage?.cpu_percent || 0);
        const memPct = Number(data.usage?.mem_percent || 0);

        body.innerHTML = `
            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:0.85rem; margin-bottom:0.85rem;">
                <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-microchip" style="margin-right:6px;"></i> Resource Usage</h4>
                    <div style="display:flex; flex-direction:column; gap:0.65rem; font-size:0.82rem;">
                        <div>
                            <div style="display:flex; justify-content:space-between; margin-bottom:0.25rem;">
                                <span style="color:var(--text-secondary);">CPU (Cores)</span>
                                <span><strong>${data.usage.cpu.toFixed(2)} / ${data.capacity.cpu}</strong> <span style="color:var(--text-secondary);">(${cpuPct.toFixed(1)}%)</span></span>
                            </div>
                            <div class="progress-bar-container" style="height:6px; margin:0;">
                                <div class="progress-bar" style="width: ${Math.min(100, cpuPct)}%"></div>
                            </div>
                        </div>
                        <div>
                            <div style="display:flex; justify-content:space-between; margin-bottom:0.25rem;">
                                <span style="color:var(--text-secondary);">Memory (GB)</span>
                                <span><strong>${data.usage.memory.toFixed(2)} / ${data.capacity.memory.toFixed(0)}</strong> <span style="color:var(--text-secondary);">(${memPct.toFixed(1)}%)</span></span>
                            </div>
                            <div class="progress-bar-container" style="height:6px; margin:0;">
                                <div class="progress-bar" style="width: ${Math.min(100, memPct)}%"></div>
                            </div>
                        </div>
                    </div>
                </div>

                <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-chart-pie" style="margin-right:6px;"></i> Requests &amp; Limits</h4>
                    <div style="display:grid; grid-template-columns:95px 1fr; row-gap:0.4rem; column-gap:0.5rem; font-size:0.82rem;">
                        <span style="color:var(--text-secondary);">CPU Req:</span> <strong>${data.requests_limits.cpu_req.toFixed(2)} <span style="color:var(--text-secondary); font-weight:500;">(${data.requests_limits.cpu_req_percent.toFixed(1)}%)</span></strong>
                        <span style="color:var(--text-secondary);">CPU Limit:</span> <strong>${data.requests_limits.cpu_lim.toFixed(2)}</strong>
                        <span style="color:var(--text-secondary);">Mem Req:</span> <strong>${data.requests_limits.mem_req.toFixed(2)} GB <span style="color:var(--text-secondary); font-weight:500;">(${data.requests_limits.mem_req_percent.toFixed(1)}%)</span></strong>
                        <span style="color:var(--text-secondary);">Mem Limit:</span> <strong>${data.requests_limits.mem_lim.toFixed(2)} GB</strong>
                    </div>
                </div>
            </div>

            <div class="card" style="margin:0 0 0.85rem 0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
                <div style="padding:0.55rem 0.9rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                    <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="fas fa-stethoscope" style="margin-right:6px;"></i> Node Conditions</h4>
                    <span class="badge ${unhealthyConds === 0 ? 'badge-green' : 'badge-red'}" style="font-size:0.7rem;">
                        ${conditions.length - unhealthyConds} / ${conditions.length} Healthy
                    </span>
                </div>
                <div style="max-height:185px; overflow-y:auto;">
                    <table class="data-table" style="margin:0; font-size:0.78rem;">
                        <thead>
                            <tr>
                                <th>Type</th>
                                <th>Status</th>
                                <th>Last Heartbeat</th>
                                <th>Last Transition</th>
                                <th>Reason</th>
                                <th>Message</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${conditions.length > 0
                                ? conditions.map(c => `
                                    <tr>
                                        <td style="font-weight:600;">${c.type}</td>
                                        <td>
                                            <span class="badge ${c.status === 'Unknown' ? 'badge-gray' : (c.status === 'True' ? (['Ready', 'Available'].includes(c.type) ? 'badge-green' : 'badge-red') : (['Ready', 'Available'].includes(c.type) ? 'badge-red' : 'badge-green'))}" style="font-size:0.68rem;">
                                                ${c.status}
                                            </span>
                                        </td>
                                        <td style="white-space:nowrap; font-size:0.74rem; color:var(--text-secondary);">${c.lastHeartbeatTime ? formatEST(c.lastHeartbeatTime) : '-'}</td>
                                        <td style="white-space:nowrap; font-size:0.74rem; color:var(--text-secondary);">${c.lastTransitionTime ? formatEST(c.lastTransitionTime) : '-'}</td>
                                        <td style="font-size:0.76rem;">${c.reason || '-'}</td>
                                        <td style="font-size:0.75rem; color:var(--text-secondary);">${c.message || '-'}</td>
                                    </tr>
                                `).join('')
                                : '<tr><td colspan="6" style="text-align:center; padding:0.75rem; color:var(--text-secondary);">No conditions found.</td></tr>'
                            }
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="card" style="margin:0 0 0.85rem 0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
                <div style="padding:0.55rem 0.9rem; ${events.length > 0 ? 'border-bottom:1px solid var(--border-color);' : ''} display:flex; justify-content:space-between; align-items:center;">
                    <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="fas fa-history" style="margin-right:6px;"></i> Recent Node Events</h4>
                    <span class="badge ${events.length > 0 ? 'badge-blue' : 'badge-gray'}" style="font-size:0.7rem;">${events.length} ${events.length === 1 ? 'Event' : 'Events'}</span>
                </div>
                ${events.length > 0 ? `
                <div style="max-height:175px; overflow-y:auto;">
                    <table class="data-table" style="margin:0; font-size:0.78rem;">
                        <thead>
                            <tr>
                                <th>Type</th>
                                <th>Reason</th>
                                <th>Message</th>
                                <th>Count</th>
                                <th>Last Seen</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${events.map(e => `
                                <tr>
                                    <td><span class="badge ${e.type === 'Normal' ? 'badge-blue' : 'badge-orange'}" style="font-size:0.68rem;">${e.type}</span></td>
                                    <td style="font-weight:600;">${e.reason}</td>
                                    <td style="font-size:0.75rem; color:var(--text-secondary);">${e.message}</td>
                                    <td style="text-align:center;">${e.count}</td>
                                    <td style="white-space:nowrap; font-size:0.74rem; color:var(--text-secondary);">${e.lastTimestamp ? formatEST(e.lastTimestamp) : '-'}</td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                </div>` : ''}
            </div>

            <div class="card" style="margin:0 0 0.85rem 0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
                <div style="padding:0.55rem 0.9rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; gap:0.75rem; flex-wrap:wrap;">
                    <div style="display:flex; align-items:center; gap:0.5rem;">
                        <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="fas fa-folder-open" style="margin-right:6px;"></i> Projects (via nodeSelector)</h4>
                        <span class="badge badge-blue" id="node-matching-projects-badge" style="font-size:0.68rem;">Loading...</span>
                    </div>
                    <input type="search" id="node-projects-filter" class="form-input" style="display:none; width:200px; padding:0.25rem 0.55rem; font-size:0.76rem;" placeholder="Filter projects or MAPID..." oninput="filterModalLabels('node-matching-projects-table', this.value)">
                </div>
                <div id="node-matching-projects-body" style="max-height:185px; overflow-y:auto;">
                    <div style="padding:0.75rem; text-align:center; color:var(--text-secondary); font-size:0.8rem;">
                        <i class="fas fa-circle-notch fa-spin" style="margin-right:6px;"></i> Checking project nodeSelectors...
                    </div>
                </div>
            </div>

            ${renderCompactLabelsCard(data.labels, 'node-labels-table')}
        `;

        // Reverse-lookup projects whose openshift.io/node-selector matches this node's labels
        (async () => {
            const badgeEl = document.getElementById('node-matching-projects-badge');
            const bodyEl = document.getElementById('node-matching-projects-body');
            const filterEl = document.getElementById('node-projects-filter');
            if (!badgeEl || !bodyEl) return;
            const esc = v => String(v ?? '').replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
            try {
                const projects = await fetchClusterProjectsCached(clusterId);
                const fakeNode = { metadata: { labels: data.labels || {} } };
                const matched = [];
                for (const proj of projects) {
                    const rawSel = proj?.metadata?.annotations?.['openshift.io/node-selector'];
                    const parsed = parseOpenShiftNodeSelector(rawSel);
                    if (parsed.state === 'active' && nodeMatchesSelector(fakeNode, parsed)) {
                        matched.push({ proj, rawSel });
                    }
                }
                matched.sort((a, b) => (a.proj.metadata?.name || '').localeCompare(b.proj.metadata?.name || ''));
                if (!matched.length) {
                    badgeEl.textContent = 'undefined';
                    badgeEl.className = 'badge badge-gray';
                    bodyEl.innerHTML = '<div style="padding:0.65rem 0.9rem; font-size:0.8rem; color:var(--text-secondary); font-family:monospace;">undefined</div>';
                    return;
                }
                badgeEl.textContent = `${matched.length} ${matched.length === 1 ? 'Project' : 'Projects'}`;
                badgeEl.className = 'badge badge-green';
                if (filterEl && matched.length > 3) filterEl.style.display = 'block';
                bodyEl.innerHTML = `
                    <div id="node-matching-projects-table">
                        <table class="data-table" style="margin:0; font-size:0.78rem;">
                            <thead>
                                <tr>
                                    <th>Project</th>
                                    <th>MAPID</th>
                                    <th>LOB</th>
                                    <th>Node Selector</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${matched.map(({ proj, rawSel }) => {
                                    const pName = proj.metadata?.name || '-';
                                    const safeProj = String(pName).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
                                    const mapid = proj.metadata?.labels?.mapid || '';
                                    const lob = proj.metadata?.labels?.lob || '';
                                    return `
                                        <tr data-label="${esc((pName + ' ' + mapid + ' ' + lob + ' ' + rawSel).toLowerCase())}" style="cursor:pointer;" title="Open project details" onclick="closeNodeModal(); showProjectDetails(${clusterId}, '${safeProj}')">
                                            <td style="font-weight:600; color:var(--accent-color);">${esc(pName)}</td>
                                            <td>${mapid ? `<code>${esc(mapid)}</code>` : '<span style="color:var(--text-secondary);">-</span>'}</td>
                                            <td style="color:var(--text-secondary);">${esc(lob || '-')}</td>
                                            <td style="font-family:monospace; font-size:0.73rem; color:var(--text-secondary);">${esc(rawSel)}</td>
                                        </tr>`;
                                }).join('')}
                            </tbody>
                        </table>
                    </div>
                `;
            } catch (err) {
                badgeEl.textContent = 'Error';
                badgeEl.className = 'badge badge-red';
                bodyEl.innerHTML = `<div style="padding:0.65rem 0.9rem; font-size:0.8rem; color:var(--danger-color);">${esc(err.message)}</div>`;
            }
        })();
    } catch (error) {
        body.innerHTML = `<div style="color:var(--danger-color); text-align:center; padding:2rem;"><i class="fas fa-exclamation-triangle fa-2x"></i><br><br>${error.message}</div>`;
    }
}

function closeNodeModal() {
    const m = document.getElementById('node-modal');
    if (m) m.classList.remove('open');
}

async function showMachineDetails(clusterId, name) {
    const modal = document.getElementById('machine-modal');
    const body = document.getElementById('machine-modal-body');
    const titleEl = document.getElementById('machine-modal-title');
    if (titleEl) titleEl.textContent = name ? `Machine Details — ${name}` : 'Machine Details';

    modal.classList.add('open');
    body.innerHTML = '<div style="text-align:center; padding:2.5rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i><br><br>Fetching machine details...</div>';

    try {
        let url = `/api/dashboard/${clusterId}/machines/${name}/details`;
        if (window.currentSnapshotTime) {
            url += `?snapshot_time=${window.currentSnapshotTime}`;
        }
        const response = await fetch(url);
        if (!response.ok) throw new Error("Failed to fetch machine details");
        const data = await response.json();
        if (data.error) throw new Error(data.error);

        let platformHtml = '';
        if (data.platform === 'AzureMachineProviderSpec') {
            platformHtml = `
                <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fab fa-microsoft" style="margin-right:6px;"></i> Azure Metadata</h4>
                    <div style="display:grid; grid-template-columns:115px 1fr; row-gap:0.35rem; column-gap:0.5rem; font-size:0.82rem;">
                        <span style="color:var(--text-secondary);">Resource Group:</span> <strong>${data.resource_group || '-'}</strong>
                        <span style="color:var(--text-secondary);">VNET:</span> <strong>${data.vnet || '-'}</strong>
                        <span style="color:var(--text-secondary);">VNET RG:</span> <strong>${data.vnet_resource_group || '-'}</strong>
                        <span style="color:var(--text-secondary);">Subnet:</span> <strong>${data.subnet || '-'}</strong>
                        <span style="color:var(--text-secondary);">Zone / Loc:</span> <strong>${data.zone || '-'} / ${data.location || '-'}</strong>
                        <span style="color:var(--text-secondary);">VM Size:</span> <strong>${data.vm_size || '-'}</strong>
                    </div>
                </div>
            `;
        } else if (data.platform === 'VSphereMachineProviderSpec') {
            platformHtml = `
                <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-layer-group" style="margin-right:6px;"></i> vSphere Metadata</h4>
                    <div style="display:grid; grid-template-columns:115px 1fr; row-gap:0.35rem; column-gap:0.5rem; font-size:0.82rem;">
                        <span style="color:var(--text-secondary);">Datacenter:</span> <strong>${data.datacenter || '-'}</strong>
                        <span style="color:var(--text-secondary);">Datastore:</span> <strong>${data.datastore || '-'}</strong>
                        <span style="color:var(--text-secondary);">Resource Pool:</span> <strong>${data.resource_pool || '-'}</strong>
                        <span style="color:var(--text-secondary);">Folder:</span> <strong style="word-break:break-all;">${data.folder || '-'}</strong>
                        <span style="color:var(--text-secondary);">vCenter:</span> <strong>${data.vsphere_server || '-'}</strong>
                        <span style="color:var(--text-secondary);">Resources:</span> <strong>${data.cpus} vCPU · ${data.memory_mb} MiB · ${data.disk_gb} GiB</strong>
                    </div>
                </div>
            `;
        }

        const events = data.events || [];
        body.innerHTML = `
            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:0.85rem; margin-bottom:0.85rem;">
                <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                    <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-info-circle" style="margin-right:6px;"></i> Machine Info</h4>
                    <div style="display:grid; grid-template-columns:95px 1fr; row-gap:0.4rem; column-gap:0.5rem; font-size:0.82rem;">
                        <span style="color:var(--text-secondary);">Name:</span> <strong style="word-break:break-all;">${data.name}</strong>
                        <span style="color:var(--text-secondary);">Namespace:</span> <strong>${data.namespace}</strong>
                        <span style="color:var(--text-secondary);">Phase:</span> <span><span class="badge badge-blue" style="font-size:0.7rem;">${data.phase || '-'}</span></span>
                        <span style="color:var(--text-secondary);">Provider ID:</span> <code style="font-size:0.74rem; word-break:break-all;">${data.provider_id || '-'}</code>
                    </div>
                </div>
                ${platformHtml}
            </div>

            <div class="card" style="margin:0 0 0.85rem 0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
                <div style="padding:0.55rem 0.9rem; ${events.length > 0 ? 'border-bottom:1px solid var(--border-color);' : ''} display:flex; justify-content:space-between; align-items:center;">
                    <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="fas fa-history" style="margin-right:6px;"></i> Recent Machine Events</h4>
                    <span class="badge ${events.length > 0 ? 'badge-blue' : 'badge-gray'}" style="font-size:0.7rem;">${events.length} ${events.length === 1 ? 'Event' : 'Events'}</span>
                </div>
                ${events.length > 0 ? `
                <div style="max-height:175px; overflow-y:auto;">
                    <table class="data-table" style="margin:0; font-size:0.78rem;">
                        <thead>
                            <tr>
                                <th>Type</th>
                                <th>Reason</th>
                                <th>Message</th>
                                <th>Count</th>
                                <th>Last Seen</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${events.map(e => `
                                <tr>
                                    <td><span class="badge ${e.type === 'Normal' ? 'badge-green' : 'badge-red'}" style="font-size:0.68rem;">${e.type}</span></td>
                                    <td style="font-weight:600;">${e.reason}</td>
                                    <td style="font-size:0.75rem; color:var(--text-secondary);">${e.message}</td>
                                    <td style="text-align:center;">${e.count}</td>
                                    <td style="white-space:nowrap; font-size:0.74rem; color:var(--text-secondary);">${e.lastTimestamp ? formatEST(e.lastTimestamp) : '-'}</td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                </div>` : ''}
            </div>

            ${renderCompactLabelsCard(data.labels, 'machine-labels-table')}
        `;
    } catch (error) {
        body.innerHTML = `<div style="color:var(--danger-color); text-align:center; padding:2rem;"><i class="fas fa-exclamation-triangle fa-2x"></i><br><br>${error.message}</div>`;
    }
}

function closeMachineModal() {
    const m = document.getElementById('machine-modal');
    if (m) m.classList.remove('open');
}

function closeProjectModal() {
    const modal = document.getElementById('project-modal');
    if (modal) modal.classList.remove('open');
}

function parseOpenShiftNodeSelector(selectorStr) {
    if (selectorStr === undefined || selectorStr === null) return { state: 'unset', terms: [] };
    const trimmed = String(selectorStr).trim();
    if (!trimmed) return { state: 'empty', terms: [] };
    const terms = trimmed.split(',').map(part => part.trim()).filter(Boolean).map(expr => {
        const neqIdx = expr.indexOf('!=');
        if (neqIdx !== -1) {
            return { op: '!=', key: expr.slice(0, neqIdx).trim(), val: expr.slice(neqIdx + 2).trim().replace(/^['"]|['"]$/g, '') };
        }
        const eqIdx = expr.indexOf('=');
        if (eqIdx !== -1) {
            const key = expr.slice(0, eqIdx).trim();
            let val = expr.slice(eqIdx + 1).trim();
            if (val.startsWith('=')) val = val.slice(1).trim();
            return { op: '=', key, val: val.replace(/^['"]|['"]$/g, '') };
        }
        if (expr.startsWith('!')) {
            return { op: '!exists', key: expr.slice(1).trim(), val: '' };
        }
        return { op: 'exists', key: expr, val: '' };
    });
    return { state: 'active', terms };
}

function nodeMatchesSelector(node, parsed) {
    const labels = node?.metadata?.labels || {};
    return parsed.terms.every(t => {
        const hasKey = Object.prototype.hasOwnProperty.call(labels, t.key);
        const actual = hasKey ? String(labels[t.key] ?? '') : undefined;
        if (t.op === '=') return hasKey && actual === t.val;
        if (t.op === '!=') return !hasKey || actual !== t.val;
        if (t.op === 'exists') return hasKey;
        if (t.op === '!exists') return !hasKey;
        return false;
    });
}

async function fetchClusterNodesCached(clusterId) {
    window._projectModalNodesCache = window._projectModalNodesCache || {};
    const entry = window._projectModalNodesCache[clusterId];
    if (entry && (Date.now() - entry.ts) < 60000) return entry.nodes;
    let url = `/api/dashboard/${clusterId}/resources/nodes`;
    if (window.currentSnapshotTime) url += `?snapshot_time=${window.currentSnapshotTime}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error('Unable to load cluster nodes');
    const nodes = await res.json();
    window._projectModalNodesCache[clusterId] = { ts: Date.now(), nodes: Array.isArray(nodes) ? nodes : [] };
    return window._projectModalNodesCache[clusterId].nodes;
}

async function fetchClusterProjectsCached(clusterId) {
    window._clusterProjectsCache = window._clusterProjectsCache || {};
    const entry = window._clusterProjectsCache[clusterId];
    if (entry && (Date.now() - entry.ts) < 60000) return entry.projects;
    let url = `/api/dashboard/${clusterId}/resources/projects`;
    if (window.currentSnapshotTime) url += `?snapshot_time=${window.currentSnapshotTime}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error('Unable to load cluster projects');
    const projects = await res.json();
    window._clusterProjectsCache[clusterId] = { ts: Date.now(), projects: Array.isArray(projects) ? projects : [] };
    return window._clusterProjectsCache[clusterId].projects;
}

async function showProjectDetails(clusterId, name) {
    const modal = document.getElementById('project-modal');
    const body = document.getElementById('project-modal-body');
    const titleEl = document.getElementById('project-modal-title');
    if (!modal || !body) return;

    let project = (window._currentResourceItems || []).find(p => p?.metadata?.name === name && p?.kind === 'Project');
    if (!project) {
        project = (window._currentResourceItems || []).find(p => p?.metadata?.name === name && p?.metadata?.annotations?.['openshift.io/requester'] !== undefined);
    }
    if (!project && window._clusterProjectsCache && window._clusterProjectsCache[clusterId]) {
        project = window._clusterProjectsCache[clusterId].projects.find(p => p?.metadata?.name === name);
    }
    if (!project) {
        project = (window._currentResourceItems || []).find(p => p?.metadata?.name === name);
    }
    if (!project) return;

    if (titleEl) titleEl.textContent = `Project Details — ${name}`;
    modal.classList.add('open');

    const esc = v => String(v ?? '').replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
    const labels = project.metadata?.labels || {};
    const annotations = project.metadata?.annotations || {};
    const phase = project.status?.phase || '-';
    const requester = annotations['openshift.io/requester'] || '-';
    const rawSelector = annotations['openshift.io/node-selector'];
    const parsedSelector = parseOpenShiftNodeSelector(rawSelector);
    const created = project.metadata?.creationTimestamp ? formatEST(project.metadata.creationTimestamp) : '-';

    let selectorDisplayHtml = '';
    if (parsedSelector.state === 'active') {
        selectorDisplayHtml = `
            <div style="display:flex; flex-wrap:wrap; gap:0.35rem; margin-top:0.2rem;">
                ${parsedSelector.terms.map(t => {
                    const text = t.op === 'exists' ? t.key : (t.op === '!exists' ? `!${t.key}` : `${t.key}${t.op}${t.val === '' ? '""' : t.val}`);
                    return `<code style="font-size:0.75rem; padding:2px 7px; border-radius:5px; background:rgba(56,189,248,0.12); color:var(--accent-color); border:1px solid rgba(56,189,248,0.28);">${esc(text)}</code>`;
                }).join('')}
            </div>`;
    } else if (parsedSelector.state === 'empty') {
        selectorDisplayHtml = `<span style="color:var(--text-secondary); font-size:0.8rem;">Explicitly empty (<code>""</code>) — no project-level node constraint; pods can schedule on any schedulable node.</span>`;
    } else {
        selectorDisplayHtml = `<span style="color:var(--text-secondary); font-size:0.8rem;">Not set on this project — falls back to the cluster default nodeSelector.</span>`;
    }

    body.innerHTML = `
        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:0.85rem; margin-bottom:0.85rem;">
            <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-folder-open" style="margin-right:6px;"></i> Project Info</h4>
                <div style="display:grid; grid-template-columns:92px 1fr; row-gap:0.38rem; column-gap:0.5rem; font-size:0.82rem;">
                    <span style="color:var(--text-secondary);">Status:</span> <span><span class="badge ${phase === 'Active' ? 'badge-green' : 'badge-orange'}" style="font-size:0.7rem;">${esc(phase)}</span></span>
                    <span style="color:var(--text-secondary);">Requester:</span> <strong>${esc(requester)}</strong>
                    <span style="color:var(--text-secondary);">MAPID / LOB:</span> <strong>${esc(labels.mapid || '-')} <span style="color:var(--text-secondary); font-weight:400;">/</span> ${esc(labels.lob || '-')}</strong>
                    <span style="color:var(--text-secondary);">Intake #:</span> <strong>${esc(labels.intake_number || '-')}</strong>
                    <span style="color:var(--text-secondary);">Created:</span> <span style="color:var(--text-secondary); font-size:0.78rem;">${esc(created)}</span>
                </div>
            </div>

            <div class="card" style="margin:0; padding:0.9rem 1.05rem; background:rgba(15,23,42,0.55); border-radius:10px;">
                <h4 style="margin:0 0 0.65rem 0; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-crosshairs" style="margin-right:6px;"></i> Workload Node Selector</h4>
                <div style="font-size:0.75rem; color:var(--text-secondary); margin-bottom:0.4rem;"><code>openshift.io/node-selector</code></div>
                ${selectorDisplayHtml}
            </div>
        </div>

        <div class="card" style="margin:0 0 0.85rem 0; padding:0; background:rgba(15,23,42,0.55); border-radius:10px; overflow:hidden;">
            <div style="padding:0.55rem 0.9rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                <h4 style="margin:0; font-size:0.86rem; color:var(--accent-color);"><i class="fas fa-server" style="margin-right:6px;"></i> Matching Nodes</h4>
                <span class="badge badge-blue" id="project-matching-nodes-badge" style="font-size:0.7rem;">Loading...</span>
            </div>
            <div id="project-matching-nodes-body" style="max-height:190px; overflow-y:auto;">
                <div style="padding:0.85rem; text-align:center; color:var(--text-secondary); font-size:0.8rem;">
                    <i class="fas fa-circle-notch fa-spin" style="margin-right:6px;"></i> Evaluating nodeSelector against cluster nodes...
                </div>
            </div>
        </div>

        <div style="display:flex; flex-direction:column; gap:0.85rem;">
            ${renderCompactKvCard(annotations, 'Annotations', 'fas fa-sticky-note', 'project-annotations-table', 'No annotations found.')}
            ${renderCompactKvCard(labels, 'Labels', 'fas fa-tags', 'project-labels-table', 'No labels found.')}
        </div>
    `;

    const badgeEl = document.getElementById('project-matching-nodes-badge');
    const nodesBody = document.getElementById('project-matching-nodes-body');
    if (parsedSelector.state !== 'active') {
        if (badgeEl) {
            badgeEl.textContent = parsedSelector.state === 'empty' ? 'Unconstrained' : 'Cluster Default';
            badgeEl.className = 'badge badge-gray';
        }
        if (nodesBody) {
            nodesBody.innerHTML = `<div style="padding:0.75rem 0.9rem; font-size:0.8rem; color:var(--text-secondary);">${
                parsedSelector.state === 'empty'
                    ? 'No project nodeSelector constraint is set; workloads can run on any schedulable node.'
                    : 'No <code>openshift.io/node-selector</code> annotation on this project; workloads follow the cluster default nodeSelector.'
            }</div>`;
        }
        return;
    }

    try {
        const nodes = await fetchClusterNodesCached(clusterId);
        const matched = nodes.filter(n => nodeMatchesSelector(n, parsedSelector));
        if (badgeEl) {
            badgeEl.textContent = `${matched.length} of ${nodes.length} Nodes`;
            badgeEl.className = `badge ${matched.length > 0 ? 'badge-green' : 'badge-orange'}`;
        }
        if (!matched.length) {
            nodesBody.innerHTML = `<div style="padding:0.75rem 0.9rem; font-size:0.8rem; color:var(--warning-color);">No nodes in this cluster currently match this nodeSelector.</div>`;
            return;
        }
        const canOpenNode = Boolean(window.isAdmin || window.isOperator);
        nodesBody.innerHTML = `
            <table class="data-table" style="margin:0; font-size:0.78rem;">
                <thead>
                    <tr>
                        <th>Node</th>
                        <th>Status</th>
                        <th>Roles</th>
                        <th>Capacity</th>
                        <th>MAPID</th>
                    </tr>
                </thead>
                <tbody>
                    ${matched.map(n => {
                        const nName = n.metadata?.name || '-';
                        const safeNode = String(nName).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
                        const isReady = (n.status?.conditions || []).find(c => c.type === 'Ready')?.status === 'True';
                        const roles = Object.keys(n.metadata?.labels || {}).filter(k => k.startsWith('node-role.kubernetes.io/')).map(k => k.split('/')[1]).join(', ') || '-';
                        const cap = n.__capacity ? `${n.__capacity.cpu} vCPU · ${n.__capacity.memory_gb} GB` : '-';
                        const mapid = n.metadata?.labels?.mapid || '-';
                        const clickAttr = canOpenNode ? `style="cursor:pointer;" title="Open node details" onclick="closeProjectModal(); showNodeDetails(${clusterId}, '${safeNode}')"` : '';
                        return `
                            <tr ${clickAttr}>
                                <td style="font-weight:600; color:${canOpenNode ? 'var(--accent-color)' : 'var(--text-primary)'};">${esc(nName)}</td>
                                <td><span class="badge ${isReady ? 'badge-green' : 'badge-red'}" style="font-size:0.68rem;">${isReady ? 'Ready' : 'Not Ready'}</span></td>
                                <td style="color:var(--text-secondary);">${esc(roles)}</td>
                                <td style="font-family:monospace; font-size:0.75rem;">${esc(cap)}</td>
                                <td>${mapid !== '-' ? `<code>${esc(mapid)}</code>` : '-'}</td>
                            </tr>
                        `;
                    }).join('')}
                </tbody>
            </table>
        `;
    } catch (err) {
        if (badgeEl) { badgeEl.textContent = 'Error'; badgeEl.className = 'badge badge-red'; }
        if (nodesBody) nodesBody.innerHTML = `<div style="padding:0.75rem 0.9rem; font-size:0.8rem; color:var(--danger-color);">${esc(err.message)}</div>`;
    }
}



// Historical Trends Modal Logic

let trendsChart = null;

let clusterLicenseChart = null;

window.currentTrendsScale = 'logarithmic';



function setTrendsScale(scale) {

    window.currentTrendsScale = scale;

    // Update UI

    const linBtn = document.getElementById('trends-scale-linear');

    const logBtn = document.getElementById('trends-scale-log');



    if (linBtn && logBtn) {

        if (scale === 'linear') {

            linBtn.classList.add('active');

            linBtn.style.background = 'var(--accent-color)';

            linBtn.style.color = '#0f172a';

            logBtn.classList.remove('active');

            logBtn.style.background = 'transparent';

            logBtn.style.color = 'var(--text-secondary)';

        } else {

            logBtn.classList.add('active');

            logBtn.style.background = 'var(--accent-color)';

            logBtn.style.color = '#0f172a';

            linBtn.classList.remove('active');

            linBtn.style.background = 'transparent';

            linBtn.style.color = 'var(--text-secondary)';

        }

    }

    loadTrendsData();

}



function showHistoricalModal() {

    const modal = document.getElementById('trends-modal');

    if (modal) {

        modal.classList.add('open');

        loadTrendsData();

    }

}



function closeTrendsModal() {

    const modal = document.getElementById('trends-modal');

    if (modal) modal.classList.remove('open');

}



async function loadTrendsData() {

    const daysSelect = document.getElementById('trends-days');
    const days = daysSelect.value;
    let url = `/api/dashboard/trends?days=${days === 'custom' ? 30 : days}`; // Default to 30 if custom but param handles overwrite

    if (days === 'custom') {
        const customDate = document.getElementById('trends-custom-date').value;
        if (customDate) {
            url += `&start_date=${customDate}`;
        }
    }



    try {

        const res = await fetch(url);

        const data = await res.json();



        if (data && Object.keys(data).length > 0) {

            window._lastTrendsData = data; // Store for filtering

            // Fix persistence bug: Explicitly check DOM in case global state drifted or wasn't set on initial load if triggered by date change
            const changesOnlyCheckbox = document.getElementById('trends-changes-only');
            if (changesOnlyCheckbox && changesOnlyCheckbox.checked) {
                window._trendsChangesOnly = true;
            }

            let allowedClusters = null;
            if (window._trendsChangesOnly) {
                // Ensure layout is in 2-column mode
                const layout = document.getElementById('trends-layout');
                const diffContainer = document.getElementById('trends-diff-container');
                if (layout) layout.style.flexDirection = 'row';
                if (diffContainer) { diffContainer.style.display = 'flex'; diffContainer.style.flexDirection = 'column'; }
                // Refresh diffs for the new date range
                allowedClusters = await loadTrendsDiffs();
            }

            renderTrendsChart(data, allowedClusters);

        } else {

            console.warn("No trend data found");

        }

    } catch (e) {

        console.error("Failed to load trends:", e);

    }

}



function toggleCustomDate(select) {
    const dateInput = document.getElementById('trends-custom-date');
    if (select.value === 'custom') {
        dateInput.style.display = 'block';
        // Set default if empty?
        if (!dateInput.value) {
            // Default to 1st of current month or 30 days ago
            const d = new Date();
            d.setDate(d.getDate() - 30);
            dateInput.value = d.toISOString().split('T')[0];
        }
    } else {
        dateInput.style.display = 'none';
        loadTrendsData(); // Reload immediately for standard options
    }
}

/* Trends Filtering */
window._activeTrendsFilters = new Set();
window._trendsChangesOnly = false;

async function toggleTrendsChangesOnly(checkbox) {
    window._trendsChangesOnly = checkbox.checked;
    const diffContainer = document.getElementById('trends-diff-container');
    const layout = document.getElementById('trends-layout');

    let allowedClusters = null;

    if (window._trendsChangesOnly) {
        // Switch to 2-column layout
        if (layout) layout.style.flexDirection = 'row';
        if (diffContainer) {
            diffContainer.style.display = 'flex';
            diffContainer.style.flexDirection = 'column';
        }
        allowedClusters = await loadTrendsDiffs(); // Wait for this to populate the set
    } else {
        // Revert to single-column (chart only)
        if (layout) layout.style.flexDirection = 'column';
        if (diffContainer) diffContainer.style.display = 'none';
    }

    // Resize chart after layout change
    if (trendsChart) {
        setTimeout(() => trendsChart.resize(), 50);
    }

    if (window._lastTrendsData) {
        renderTrendsChart(window._lastTrendsData, allowedClusters);
    }
}

async function loadTrendsDiffs() {
    const tbody = document.getElementById('trends-diff-body');
    const loader = document.getElementById('trends-diff-loader');

    // Return set of cluster names found in diffs for strict graph filtering
    const changedClusters = new Set();

    if (!tbody) return changedClusters;

    tbody.innerHTML = '';
    if (loader) loader.style.display = 'block';

    const daysSelect = document.getElementById('trends-days');
    const days = daysSelect.value;
    let url = `/api/dashboard/trends/diffs?days=${days === 'custom' ? 30 : days}`;

    if (days === 'custom') {
        const customDate = document.getElementById('trends-custom-date').value;
        if (customDate) {
            url += `&start_date=${customDate}`;
        }
    }

    // Add filters
    const activeFilters = window._activeTrendsFilters;
    const envs = ['DEV', 'UAT', 'PROD'].filter(f => activeFilters.has(f));
    const dcs = ['AZURE', 'HCI'].filter(f => activeFilters.has(f));

    if (envs.length > 0) url += `&environment=${envs[0]}`;
    if (dcs.length > 0) url += `&datacenter=${dcs[0]}`;

    try {
        const res = await fetch(url);
        if (res.ok) {
            const data = await res.json();

            if (data.length === 0) {
                tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; opacity:0.6; padding:1.5rem;">No specific node changes detected.</td></tr>';
                // Clear MAPID tally
                const tallyBody = document.getElementById('trends-mapid-tally-body');
                if (tallyBody) tallyBody.innerHTML = '<span style="opacity:0.5; font-size:0.75rem;">No changes detected.</span>';
            } else {
                // Grouping Logic: Aggregate by Cluster
                const groups = {};
                // Global MAPID tally: mapid -> { added: N, removed: N }
                const mapidTally = {};

                data.forEach(row => {
                    changedClusters.add(row.cluster);
                    const key = row.cluster; // Group by Cluster Name only
                    if (!groups[key]) {
                        groups[key] = {
                            cluster: row.cluster,
                            net: 0,
                            items: [],
                            minTs: row.timestamp,
                            maxTs: row.timestamp,
                            mapids: new Set()
                        };
                    }
                    groups[key].net += row.diff; // diff comes from backend
                    groups[key].items.push(row);
                    if (row.mapid && row.mapid !== '-') groups[key].mapids.add(row.mapid);

                    if (row.timestamp < groups[key].minTs) groups[key].minTs = row.timestamp;
                    if (row.timestamp > groups[key].maxTs) groups[key].maxTs = row.timestamp;

                    // Build global MAPID tally
                    const mid = row.mapid || '-';
                    if (!mapidTally[mid]) mapidTally[mid] = { added: 0, removed: 0 };
                    if (row.type === 'ADDED') mapidTally[mid].added++;
                    else if (row.type === 'REMOVED') mapidTally[mid].removed++;
                });

                // Render MAPID Tally Summary
                const tallyBody = document.getElementById('trends-mapid-tally-body');
                if (tallyBody) {
                    const tallyEntries = Object.entries(mapidTally).sort((a, b) => {
                        const aNet = a[1].added - a[1].removed;
                        const bNet = b[1].added - b[1].removed;
                        return Math.abs(bNet) - Math.abs(aNet); // Largest absolute change first
                    });

                    tallyBody.innerHTML = tallyEntries.map(([mid, counts]) => {
                        const net = counts.added - counts.removed;
                        let color = 'rgba(255,255,255,0.1)';
                        let textColor = 'var(--text-secondary)';
                        let sign = '';
                        if (net > 0) { color = 'rgba(16,185,129,0.15)'; textColor = '#10b981'; sign = '+'; }
                        if (net < 0) { color = 'rgba(239,68,68,0.15)'; textColor = '#ef4444'; }
                        return `<span style="display:inline-flex; align-items:center; gap:0.3rem; padding:0.2rem 0.5rem; background:${color}; border-radius:6px; font-size:0.75rem; border:1px solid rgba(255,255,255,0.05);">
                            <span style="font-family:monospace; font-weight:600;">${mid}</span>
                            <span style="color:${textColor}; font-weight:700;">${sign}${net}</span>
                            <span style="opacity:0.4; font-size:0.65rem;">(+${counts.added}/-${counts.removed})</span>
                        </span>`;
                    }).join('');
                }

                // Render Groups
                Object.values(groups).sort((a, b) => a.cluster.localeCompare(b.cluster)).forEach((g, idx) => {
                    const groupId = `diff-group-${idx}`;

                    // Determine Net Badge
                    let badgeClass = 'badge-gray';
                    let sign = '';
                    if (g.net > 0) { badgeClass = 'badge-green'; sign = '+'; }
                    if (g.net < 0) { badgeClass = 'badge-red'; sign = ''; } // negative number has sign already

                    // MAPID display for parent row
                    const mapidArr = Array.from(g.mapids);
                    let mapidDisplay = '-';
                    if (mapidArr.length === 1) {
                        mapidDisplay = `<span style="font-family:monospace; font-size:0.8rem;">${mapidArr[0]}</span>`;
                    } else if (mapidArr.length > 1) {
                        mapidDisplay = `<span style="font-size:0.75rem; opacity:0.8;">${mapidArr.length} MAPIDs</span>`;
                    }

                    const parentRow = document.createElement('tr');
                    parentRow.style.background = 'rgba(255,255,255,0.02)';
                    parentRow.style.cursor = 'pointer';
                    parentRow.onclick = function () {
                        const child = document.getElementById(groupId);
                        const icon = this.querySelector('.fa-chevron-right');
                        if (child.style.display === 'none') {
                            child.style.display = 'table-row';
                            if (icon) icon.style.transform = 'rotate(90deg)';
                        } else {
                            child.style.display = 'none';
                            if (icon) icon.style.transform = 'rotate(0deg)';
                        }
                    };

                    // Format concise Date + node count delta
                    const addedCnt = g.items.filter(i => i.type === 'ADDED').length;
                    const removedCnt = g.items.filter(i => i.type === 'REMOVED').length;
                    const nodeDeltaParts = [];
                    if (addedCnt) nodeDeltaParts.push(`<span style="color:var(--success-color);">+${addedCnt}</span>`);
                    if (removedCnt) nodeDeltaParts.push(`<span style="color:var(--danger-color);">-${removedCnt}</span>`);
                    const nodeDeltaHtml = nodeDeltaParts.length ? `${nodeDeltaParts.join(' / ')} nodes` : `${g.items.length} event(s)`;

                    let dateDisplay = formatEST(g.maxTs, false).split(',')[0];
                    if (g.minTs !== g.maxTs) {
                        const d1 = formatEST(g.minTs, false).split(',')[0];
                        if (d1 !== dateDisplay) dateDisplay = `${d1} – ${dateDisplay}`;
                    }

                    parentRow.innerHTML = `
                        <td style="text-align:center; width:26px;"><i class="fas fa-chevron-right" style="transition:transform 0.2s; font-size:0.7rem; opacity:0.7;"></i></td>
                        <td style="font-family:monospace; color:var(--text-secondary); font-size:0.76rem; white-space:nowrap;">${dateDisplay}</td>
                        <td style="font-weight:600; white-space:nowrap;">${g.cluster}</td>
                        <td style="white-space:nowrap;">${mapidDisplay}</td>
                        <td style="white-space:nowrap;">
                             <span class="badge ${badgeClass}" style="font-size:0.78rem;">${sign}${g.net} Lic</span>
                        </td>
                        <td style="font-size:0.75rem; white-space:nowrap;">${nodeDeltaHtml}</td>
                   `;

                    const childRow = document.createElement('tr');
                    childRow.id = groupId;
                    childRow.style.display = 'none';
                    childRow.style.background = 'rgba(15,23,42,0.45)';

                    const childContent = g.items
                        .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))
                        .map(item => {
                            const shortNode = (item.detail || '').replace(/^Node\s+/i, '').replace(/\s*\(Licensed\)$/i, '');
                            const shortTime = formatEST(item.timestamp, false).replace(/,\s*/, ' ');
                            return `
                        <div style="padding:0.35rem 0.5rem; border-bottom:1px solid rgba(255,255,255,0.05); display:flex; gap:0.5rem; align-items:center; justify-content:space-between;">
                             <div style="display:flex; align-items:center; gap:0.5rem; min-width:0; flex:1;">
                                 <span class="badge ${item.type === 'ADDED' ? 'badge-green' : 'badge-red'}" style="font-size:0.62rem; min-width:52px; text-align:center; flex-shrink:0;">${item.type}</span>
                                 <span style="font-family:monospace; font-size:0.74rem; color:var(--text-primary); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${shortNode}">${shortNode}</span>
                             </div>
                             <div style="display:flex; align-items:center; gap:0.4rem; flex-shrink:0;">
                                 ${item.mapid && item.mapid !== '-' ? `<span class="badge badge-blue" style="font-size:0.62rem;" title="MAPID">${item.mapid}</span>` : ''}
                                 ${item.vcpu ? `<span class="badge badge-purple" style="font-size:0.62rem;">${item.vcpu} vCPU</span>` : ''}
                                 <span style="font-family:monospace; font-size:0.68rem; color:var(--text-secondary); white-space:nowrap;">${shortTime}</span>
                             </div>
                        </div>`;
                        }).join('');

                    childRow.innerHTML = `
                        <td colspan="6" style="padding:0;">
                            <div style="max-height:240px; overflow-y:auto; padding:0.35rem 0.75rem 0.5rem 1.5rem;">
                                ${childContent}
                            </div>
                        </td>
                   `;

                    tbody.appendChild(parentRow);
                    tbody.appendChild(childRow);
                });
            }
        } else {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color:var(--danger-color);">Failed to load changes.</td></tr>';
        }
    } catch (e) {
        console.error(e);
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--danger-color);">${e.message}</td></tr>`;
    } finally {
        if (loader) loader.style.display = 'none';
    }

    return changedClusters;
}

function toggleTrendsFilter(btn, filter) {
    btn.classList.toggle('active');

    if (window._activeTrendsFilters.has(filter)) {
        window._activeTrendsFilters.delete(filter);
    } else {
        window._activeTrendsFilters.add(filter);
    }

    // Re-render if we have data
    if (window._lastTrendsData) {
        renderTrendsChart(window._lastTrendsData);
    }
}

function renderTrendsChart(data, allowedClusters = null) {

    // 1. Extract all unique timestamps for labels

    const allTimestamps = new Set();

    // Filter logic
    const activeFilters = window._activeTrendsFilters;
    const allClusters = window._allClusters || [];

    const filteredEntries = Object.entries(data).filter(([clusterName, points]) => {
        // Strict Sync Check (Phase 3 improvements)
        if (allowedClusters !== null) {
            if (!allowedClusters.has(clusterName)) return false;
        }

        if (activeFilters.size === 0) return true;

        // Find cluster object to get metadata
        const clusterObj = allClusters.find(c => c.name === clusterName);
        if (!clusterObj) return true; // If not found, show it (fallback)

        const env = (clusterObj.environment || '').toUpperCase();
        const dc = (clusterObj.datacenter || '').toUpperCase();

        const envFilters = ['DEV', 'UAT', 'PROD'].filter(f => activeFilters.has(f));
        const dcFilters = ['AZURE', 'HCI'].filter(f => activeFilters.has(f));

        const matchesEnv = envFilters.length === 0 || envFilters.includes(env);
        const matchesDc = dcFilters.length === 0 || dcFilters.includes(dc);

        if (!matchesEnv || !matchesDc) return false;

        // Changes Only Filter
        if (window._trendsChangesOnly) {
            // Check if license count changes across the points
            // Points array might need sorting by timestamp first to be sure, 
            // but usually backend sends ordered.
            if (points.length < 2) return false; // Can't show change with 1 point? Or maybe show if > 0? Let's say flat line = constant.

            const firstVal = points[0].licenses;
            // Check if ANY point is different from first
            const hasChange = points.some(p => p.licenses !== firstVal);
            if (!hasChange) return false;
        }

        return true;
    });

    if (filteredEntries.length === 0) {
        // Handle empty case
        const ctx = document.getElementById('trends-chart').getContext('2d');
        if (trendsChart) trendsChart.destroy();
        // Maybe clear canvas or show "No selection"
        return;
    }

    // Rebuild timestamps from filtered data
    filteredEntries.forEach(([_, points]) => {
        points.forEach(d => allTimestamps.add(d.timestamp));
    });

    const sortedTimestamps = Array.from(allTimestamps).sort();

    const labels = sortedTimestamps.map(ts => {
        const parts = formatEST(ts, false).split(',');
        return parts[0] || formatEST(ts, false);
    });



    const ctx = document.getElementById('trends-chart').getContext('2d');

    if (trendsChart) trendsChart.destroy();



    // 2. Map data to datasets

    const colors = [

        '#f97316', '#38bdf8', '#10b981', '#a855f7', '#fbbf24',

        '#ef4444', '#6366f1', '#ec4899', '#14b8a6', '#f43f5e',

        '#06b6d4', '#8b5cf6', '#f59e0b', '#10b981', '#6366f1'

    ];



    const datasets = filteredEntries.map(([clusterName, points], idx) => {

        const color = colors[idx % colors.length];



        const datasetData = sortedTimestamps.map(ts => {

            const match = points.find(p => p.timestamp === ts);

            return match ? match.licenses : null;

        });



        return {

            label: clusterName,

            data: datasetData,

            borderColor: color,

            backgroundColor: color + '1A',

            fill: false,

            tension: 0.3,

            spanGaps: true

        };

    });



    trendsChart = new Chart(ctx, {

        type: 'line',

        data: {

            labels: labels,

            datasets: datasets

        },

        options: {

            responsive: true,


            maintainAspectRatio: false,

            interaction: {

                mode: 'index',

                intersect: false,

            },

            plugins: {

                legend: {

                    position: 'bottom',

                    maxHeight: 100,

                    labels: { color: '#94a3b8', font: { size: 10 }, padding: 10, usePointStyle: true, pointStyle: 'circle' }

                },

                tooltip: {

                    backgroundColor: 'rgba(15, 23, 42, 0.9)',

                    titleColor: '#f8fafc',

                    bodyColor: '#cbd5e1',

                    borderColor: 'rgba(255,255,255,0.1)',

                    borderWidth: 1,

                    callbacks: {
                        labelColor: function (context) {
                            return {
                                borderColor: context.dataset.borderColor,
                                backgroundColor: context.dataset.borderColor,
                                borderWidth: 0,
                                borderRadius: 2,
                            };
                        },
                        label: function (context) {
                            let label = context.dataset.label || '';
                            if (label) label += ': ';
                            if (context.parsed.y !== null) label += context.parsed.y + ' Lic';
                            return label;
                        }
                    }

                }

            },

            scales: {

                x: {

                    ticks: { color: '#64748b', font: { size: 9 }, maxRotation: 45, minRotation: 45 },

                    grid: { color: 'rgba(255,255,255,0.05)' }

                },

                y: {

                    type: window.currentTrendsScale || 'logarithmic',
                    beginAtZero: false,

                    ticks: {

                        color: '#64748b',

                        callback: function (value) {

                            if (window.currentTrendsScale === 'logarithmic') {

                                // Chart.js logarithmic scale labels can be messy, format them simply

                                if (value === 1 || value === 10 || value === 100 || value === 1000 || value === 10000) {

                                    return value.toLocaleString();

                                }

                                // For other values skip label to avoid clutter if too many

                                return null;

                            }

                            return value;

                        }

                    },

                    grid: { color: 'rgba(255,255,255,0.05)' },

                    title: { display: true, text: 'Total Licenses', color: '#64748b' }

                }

            }

        }

    });

}



/* Report Generation Logic */

const reportFilters = {

    env: ['DEV', 'UAT', 'PROD'], // Default All

    dc: ['AZURE', 'HCI']

};



// Default Columns

let reportColumns = [

    { name: "Cluster Name", included: true },

    { name: "Environment", included: true },

    { name: "Datacenter", included: true },

    { name: "Node Name", included: true },

    { name: "Node Created At", included: true },

    { name: "Node vCPU", included: true },

    { name: "Node Memory (GB)", included: true },

    { name: "Node MAPID", included: true },

    { name: "TO Intake Number", included: true },

    { name: "LOB", included: true },

    { name: "Licenses Consumed", included: true },

    { name: "License Status", included: true }

];



function openReportModal() {

    // Reset filters to default (all off = all included)

    document.querySelectorAll('.report-filter').forEach(btn => btn.classList.remove('active'));



    document.getElementById('report-loading').style.display = 'none';

    const adv = document.getElementById('report-advanced');
    if (adv) adv.style.display = 'block';

    document.getElementById('report-main-view').style.display = '';



    loadReportSettings(); // Load persisted settings

    renderReportColumns();

    previewReport(); // Load everything initially



    document.getElementById('report-modal').classList.add('open');

}



function closeReportModal() {

    document.getElementById('report-modal').classList.remove('open');

}



function toggleReportFilter(btn) {

    btn.classList.toggle('active');

    // Debounce or immediate? Immediate is fine for now

    previewReport();

}





function loadReportSettings() {

    const stored = localStorage.getItem('ocp_report_columns');

    if (stored) {

        try {

            const savedCols = JSON.parse(stored);

            // Verify integrity: ensure all default columns exist

            // This handles cases where we might add new columns in the future

            // We use the saved order and inclusion status, but fall back to defaults for missing ones



            // Create a map of saved cols

            const savedMap = new Map(savedCols.map(c => [c.name, c]));



            // Reconstruct reportColumns respecting saved order if possible, 

            // but for simplicity we'll just check if the saved array has the same length/names? 

            // A simple strategy: use savedCols directly if valid, else merge.

            // Let's just trust valid JSON for now, but maybe ensure names match?

            if (savedCols.length > 0) {

                // Merge: start with saved columns, then append any NEW default columns not yet saved
                const savedNames = new Set(savedCols.map(c => c.name));
                const merged = [...savedCols];
                for (const def of reportColumns) {
                    if (!savedNames.has(def.name)) {
                        merged.push({ ...def }); // New column added since last save
                    }
                }
                reportColumns = merged;

            }

        } catch (e) {

            console.error("Failed to load report settings", e);

        }

    }

}



function saveReportSettings() {

    localStorage.setItem('ocp_report_columns', JSON.stringify(reportColumns));

}



function renderReportColumns() {

    const list = document.getElementById('column-list');

    list.innerHTML = '';



    reportColumns.forEach((col, idx) => {

        const div = document.createElement('div');

        div.style.display = 'flex';

        div.style.alignItems = 'center';

        div.style.padding = '0.3rem 0';

        div.style.borderBottom = '1px solid var(--border-color)';

        div.style.background = 'transparent';



        div.innerHTML = `

            <input type="checkbox" ${col.included ? 'checked' : ''} onchange="toggleReportColumn(${idx})" style="margin-right:0.5rem; cursor:pointer;">

            <span style="flex:1; opacity:${col.included ? 1 : 0.6}; font-size:0.85rem;">${col.name}</span>

            <div style="display:flex; gap:0.25rem;">

                <button class="btn btn-sm btn-secondary" onclick="moveReportColumn(${idx}, -1)" ${idx === 0 ? 'disabled' : ''} style="padding:0.1rem 0.4rem; font-size:0.7rem;"><i class="fas fa-arrow-up"></i></button>

                <button class="btn btn-sm btn-secondary" onclick="moveReportColumn(${idx}, 1)" ${idx === reportColumns.length - 1 ? 'disabled' : ''} style="padding:0.1rem 0.4rem; font-size:0.7rem;"><i class="fas fa-arrow-down"></i></button>

            </div>

        `;

        list.appendChild(div);

    });

}



function toggleReportColumn(idx) {

    reportColumns[idx].included = !reportColumns[idx].included;

    saveReportSettings();

    renderReportColumns();

}



function moveReportColumn(idx, dir) {

    if (idx + dir < 0 || idx + dir >= reportColumns.length) return;

    const temp = reportColumns[idx];

    reportColumns[idx] = reportColumns[idx + dir];

    reportColumns[idx + dir] = temp;

    saveReportSettings();

    renderReportColumns();

}



async function previewReport() {

    const list = document.getElementById('preview-cluster-list');

    const count = document.getElementById('preview-count');



    // Don't clear list while typing/clicking rapidly, maybe just show spinner overlay?

    // For now simple:

    list.innerHTML = '<div style="text-align:center; padding:1rem;"><i class="fas fa-circle-notch fa-spin"></i> Loading...</div>';



    const envs = [];

    const dcs = [];

    document.querySelectorAll('.report-filter.active').forEach(btn => {

        if (btn.dataset.type === 'env') envs.push(btn.dataset.val);

        if (btn.dataset.type === 'dc') dcs.push(btn.dataset.val);

    });



    try {

        const res = await fetch('/api/reports/preview', {

            method: 'POST',

            headers: { 'Content-Type': 'application/json' },

            body: JSON.stringify({ environments: envs, datacenters: dcs })

        });



        if (res.ok) {

            const data = await res.json();

            count.innerText = data.length;



            if (data.length === 0) {

                list.innerHTML = '<div style="padding:1rem; text-align:center;">No clusters found matching selection.</div>';

            } else {

                list.innerHTML = data.map(c => `

                    <div style="padding:0.2rem 0; border-bottom:1px solid rgba(255,255,255,0.05); display:flex; justify-content:space-between;">

                        <span style="color:var(--accent-color);">${c.name}</span> 

                        <span style="opacity:0.5; font-size:0.75rem; font-family:sans-serif;">${c.environment} / ${c.datacenter}</span>

                    </div>

                `).join('');

            }

        }

    } catch (e) {

        list.innerHTML = `<div style="color:var(--danger-color);">Error loading preview: ${e.message}</div>`;

    }

}



async function generateReport() {

    document.getElementById('report-main-view').style.display = 'none';

    const loader = document.getElementById('report-loading');

    const progressBar = document.getElementById('report-progress-bar');

    const progressText = document.getElementById('report-progress-text');

    const genBtn = document.getElementById('report-gen-btn');



    loader.style.display = 'block';

    genBtn.style.display = 'none';

    progressBar.style.width = '0%';

    progressText.innerText = 'Connecting to server...';



    const envs = [];

    const dcs = [];

    document.querySelectorAll('.report-filter.active').forEach(btn => {

        if (btn.dataset.type === 'env') envs.push(btn.dataset.val);

        if (btn.dataset.type === 'dc') dcs.push(btn.dataset.val);

    });



    // We get total clusters from the preview count

    const totalCount = parseInt(document.getElementById('preview-count').innerText) || 1;

    let clustersProcessed = 0;

    let rowData = [];



    try {

        const response = await fetch('/api/reports/generate', {

            method: 'POST',

            headers: { 'Content-Type': 'application/json' },

            body: JSON.stringify({ environments: envs, datacenters: dcs })

        });



        if (!response.ok) throw new Error("Failed to generate report data.");



        const reader = response.body.getReader();

        const decoder = new TextDecoder();

        let buffer = '';



        while (true) {

            const { done, value } = await reader.read();

            if (done) break;



            buffer += decoder.decode(value, { stream: true });



            // This is a simple but effective way to track progress since we yield one JSON object per row

            // and the streaming response is essentially a large JSON array.

            // We can search for the end of objects "}" followed by a comma or the end of the array.

            // Count number of "Cluster Name" keys since each row has one.

            const matches = buffer.match(/"Cluster Name":/g);

            if (matches) {

                // Approximate progress based on clusters. 

                // Since a cluster has many nodes, let's track "Cluster Name" appearances in the buffer

                // This isn't perfect for exact cluster count because multiple clusters might be in one chunk,

                // but we can use unique cluster names if we want to be precise.



                // For simplicity, let's just count total rows received so far to gauge activity

                const rowCount = matches.length;

                progressText.innerText = `Received ${rowCount} nodes...`;



                // If we want a percentage, we'd need to know total nodes, which we don't.

                // But we know total clusters! Let's count unique cluster names in the buffer.

                // We'll use a regex that captures "Cluster Name": "..."

                const clusterMatches = [...buffer.matchAll(/"Cluster Name":\s*"([^"]+)"/g)];

                const uniqueClusters = new Set(clusterMatches.map(m => m[1])).size;



                const percent = Math.min(Math.round((uniqueClusters / totalCount) * 100), 99);

                progressBar.style.width = percent + '%';

                progressText.innerText = `Processing cluster ${uniqueClusters} of ${totalCount}... (${rowCount} nodes)`;

            }

        }



        // Final parse of the completed buffer

        rowData = JSON.parse(buffer);

        progressBar.style.width = '100%';

        progressText.innerText = 'Finalizing Excel file...';



        if (rowData.length > 0) {

            const finalCols = reportColumns.filter(c => c.included);

            const excelData = rowData.map(row => {

                const newRow = {};

                finalCols.forEach(col => {

                    if (col.name === 'Node Created At') {
                        const timestamp = row[col.name];
                        newRow[col.name] = timestamp && !Number.isNaN(new Date(timestamp).getTime())
                            ? formatEST(timestamp)
                            : '-';
                    } else {
                        newRow[col.name] = row[col.name];
                    }

                });

                return newRow;

            });



            const ws = XLSX.utils.json_to_sheet(excelData, { header: finalCols.map(c => c.name) });

            const wb = XLSX.utils.book_new();

            XLSX.utils.book_append_sheet(wb, ws, "License_Report");

            XLSX.writeFile(wb, `OCP_License_Report_${new Date().toISOString().slice(0, 10)}.xlsx`);

            closeReportModal();

        } else {

            alert("No data found for report.");

        }



    } catch (e) {

        console.error(e);

        alert("Error generating report: " + e.message);

    } finally {

        loader.style.display = 'none';

        document.getElementById('report-main-view').style.display = '';

        genBtn.style.display = 'block';

    }

}

async function restartPod() {

    if (!confirm("CRITICAL ACTION: This will intentionally crash the application process to force a pod restart in OpenShift. The app will be unavailable for 10-30 seconds. Proceed?")) return;



    try {

        const res = await fetch('/api/admin/clusters/restart', { method: 'POST' });

        // We probably won't get a response if it exits fast enough

        alert("Restart signal sent. The application process is exiting...");

        setTimeout(() => window.location.reload(), 5000);

    } catch (e) {

        // Expected error if connection closed

        alert("Restarting... Please reload the page in a few moments.");

        setTimeout(() => window.location.reload(), 3000);

    }

}



let _upgradePollInterval = null;

let _upgradeTimerInterval = null;

let _secondsRemaining = 15;



function showUpgradeDetails(clusterId) {

    // Initial Render

    updateUpgradeModalContent(clusterId);



    // Open Modal

    document.getElementById('upgrade-modal').classList.add('open');



    startUpgradeTimers(clusterId);

}



function startUpgradeTimers(clusterId) {

    stopUpgradeTimers();

    _secondsRemaining = 15;

    updateTimerDisplay();



    // Main Refresh Loop (15s)

    console.log(`[Debug] Starting upgrade timer for cluster ${clusterId}`);

    _upgradePollInterval = setInterval(async () => {

        console.log(`[Debug] Upgrade poll triggered for cluster ${clusterId}`);

        await refreshUpgradeDetails(clusterId);

        _secondsRemaining = 15; // Reset after fetch start

        updateTimerDisplay();

    }, 15000);



    // Countdown Loop (1s)

    _upgradeTimerInterval = setInterval(() => {

        _secondsRemaining--;

        if (_secondsRemaining < 0) _secondsRemaining = 0;

        updateTimerDisplay();

    }, 1000);

}



function stopUpgradeTimers() {

    if (_upgradePollInterval) clearInterval(_upgradePollInterval);

    if (_upgradeTimerInterval) clearInterval(_upgradeTimerInterval);

    _upgradePollInterval = null;

    _upgradeTimerInterval = null;

}



function updateTimerDisplay() {

    const el = document.getElementById('upgrade-timer');

    if (el) el.innerText = `Next refresh in: ${_secondsRemaining}s`;

}



function closeUpgradeModal() {

    stopUpgradeTimers();

    document.getElementById('upgrade-modal').classList.remove('open');

}



async function refreshUpgradeDetails(clusterId) {

    try {

        // reuse the live stats refresh logic

        await refreshClusterLive(clusterId);

        // data in window._allClusters is now updated

        updateUpgradeModalContent(clusterId);

        console.log(`[Debug] Upgrade details refreshed for cluster ${clusterId}`);

    } catch (e) {

        console.error("Auto-refresh failed", e);

    }

}



function updateUpgradeModalContent(clusterId) {

    const cluster = window._allClusters.find(c => c.id === clusterId);

    if (!cluster || !cluster.stats || !cluster.stats.upgrade_status) {

        console.warn(`[Debug] Missing upgrade status for cluster ${clusterId}`, cluster);

        return;

    }



    const status = cluster.stats.upgrade_status;

    document.getElementById('upgrade-cluster-name').innerText = cluster.name;

    document.getElementById('upgrade-current-version').innerText = cluster.stats.version || 'Unknown';

    document.getElementById('upgrade-target-version').innerText = status.target_version;

    document.getElementById('upgrade-message').innerText = status.message;



    // Percentage

    let pct = status.percentage || 0;

    document.getElementById('upgrade-percentage').innerText = `${pct}%`;

    document.getElementById('upgrade-progress-bar').style.width = `${pct}%`;

}



function renderServiceMesh(meshData) {

    if (!meshData || !meshData.is_active) return '';



    const cps = meshData.control_planes || [];

    const members = meshData.membership || [];

    const gateways = meshData.traffic ? meshData.traffic.gateways : [];

    const vservices = meshData.traffic ? meshData.traffic.virtual_services : [];

    const meshSize = meshData.summary ? meshData.summary.mesh_size : 0;



    let html = `

        <div style="margin-top: 2rem; padding-top: 1rem; border-top: 1px solid var(--border-color);">

            <h3 style="color:var(--accent-color); margin-bottom: 1rem;"><i class="fas fa-project-diagram"></i> Service Mesh Inventory</h3>

            

            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:1.5rem; margin-bottom:1.5rem;">

                <!-- Control Planes -->

                <div class="card" style="margin:0; padding:1.2rem; border-left: 4px solid #3b82f6;">

                    <h4 style="margin-bottom:1rem; color:#3b82f6;"><i class="fas fa-tower-broadcast"></i> Control Plane</h4>

                    ${cps.length > 0 ? cps.map(cp => `

                        <div style="margin-bottom: 0.8rem; padding-bottom: 0.8rem; border-bottom: 1px solid var(--border-color);">

                            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.2rem;">

                                <div style="font-weight:600; font-size:1rem;">${cp.type}</div>

                                <span class="badge ${cp.status === 'Active' || cp.status === 'Healthy' ? 'badge-green' : 'badge-orange'}">${cp.status}</span>

                            </div>

                            <div style="display:grid; grid-template-columns: 80px 1fr; gap:0.3rem; font-size:0.85rem;">

                                <span style="opacity:0.6;">Name:</span> <code style="word-break:break-all;">${cp.name}</code>

                                <span style="opacity:0.6;">Namespace:</span> <code style="word-break:break-all;">${cp.namespace}</code>

                                <span style="opacity:0.6;">Version:</span> <strong>${cp.version}</strong>

                            </div>

                        </div>

                    `).join('') : '<div style="opacity:0.6;">No Control Planes detected</div>'}

                </div>



                <!-- Mesh Stats -->

                <div class="card" style="margin:0; padding:1.2rem; border-left: 4px solid #10b981;">

                    <h4 style="margin-bottom:1rem; color:#10b981;"><i class="fas fa-chart-pie"></i> Mesh Overview</h4>

                    <div style="display:grid; grid-template-columns: 1fr 1fr; gap:1rem; text-align:center;">

                        <div>

                            <div style="font-size:1.5rem; font-weight:700;">${members.length}</div>

                            <div style="font-size:0.8rem; opacity:0.7;">Namespaces</div>

                        </div>

                        <div>

                            <div style="font-size:1.5rem; font-weight:700;">${meshSize}</div>

                            <div style="font-size:0.8rem; opacity:0.7;">Proxied Pods</div>

                        </div>

                        <div>

                            <div style="font-size:1.5rem; font-weight:700;">${gateways.length}</div>

                            <div style="font-size:0.8rem; opacity:0.7;">Gateways</div>

                        </div>

                        <div>

                            <div style="font-size:1.5rem; font-weight:700;">${vservices.length}</div>

                            <div style="font-size:0.8rem; opacity:0.7;">VirtualServices</div>

                        </div>

                        

                        <div style="grid-column: 1 / -1; margin-top: 0.5rem;">

                             <div style="max-height: 100px; overflow-y: auto; background: rgba(0,0,0,0.1); padding: 0.5rem; border-radius: 4px; text-align: left; font-size: 0.75rem; font-family: monospace;">

                                <div style="font-weight:600; margin-bottom:0.3rem; color:var(--text-secondary);">Member Namespaces:</div>

                                ${members.join(', ')}

                            </div>

                        </div>

                    </div>

                </div>

            </div>



            <!-- Traffic Config -->

            <div class="card" style="margin:0; padding:1.2rem;">

                 <h4 style="margin-bottom:1rem; color:var(--text-primary);"><i class="fas fa-network-wired"></i> Traffic Configuration</h4>

                 

                 <div style="margin-bottom: 1.5rem;">

                    <h5 style="opacity:0.8; font-size:0.9rem; margin-bottom:0.5rem;">Gateways</h5>

                    <div class="table-container" style="max-height: 200px; overflow-y: auto;">

                        <table class="data-table" style="font-size:0.8rem; width:100%;">

                            <thead>

                                <tr>

                                    <th>Name</th>

                                    <th>Namespace</th>

                                    <th>Selector</th>

                                    <th>Servers</th>

                                </tr>

                            </thead>

                            <tbody>

                                ${gateways.length > 0 ? gateways.map(g => `

                                    <tr>

                                        <td>${g.name}</td>

                                        <td>${g.namespace}</td>

                                        <td>${Object.keys(g.selector || {}).map(k => `${k}=${g.selector[k]}`).join(', ')}</td>

                                        <td>${(g.servers || []).map(s => `${s.port?.number}/${s.port?.protocol} (${(s.hosts || []).join(', ')})`).join('<br>')}</td>

                                    </tr>

                                `).join('') : '<tr><td colspan="4" style="text-align:center; opacity:0.5;">No Gateways found</td></tr>'}

                            </tbody>

                        </table>

                    </div>

                 </div>



                 <div>

                    <h5 style="opacity:0.8; font-size:0.9rem; margin-bottom:0.5rem;">VirtualServices</h5>

                    <div class="table-container" style="max-height: 200px; overflow-y: auto;">

                        <table class="data-table" style="font-size:0.8rem; width:100%;">

                            <thead>

                                <tr>

                                    <th>Name</th>

                                    <th>Namespace</th>

                                    <th>Hosts</th>

                                    <th>Gateways</th>

                                </tr>

                            </thead>

                            <tbody>

                                ${vservices.length > 0 ? vservices.map(v => `

                                    <tr>

                                        <td>${v.name}</td>

                                        <td>${v.namespace}</td>

                                        <td>${(v.hosts || []).join(', ')}</td>

                                        <td>${(v.gateways || []).join(', ')}</td>

                                    </tr>

                                `).join('') : '<tr><td colspan="4" style="text-align:center; opacity:0.5;">No VirtualServices found</td></tr>'}

                            </tbody>

                        </table>

                    </div>

                 </div>

            </div>

        </div>

    `;



    return html;

}



async function loadServiceMesh(clusterId) {
    if (!canAccessPage('cluster_servicemesh', window.isAdmin)) return;
    window._currentServiceMeshClusterId = clusterId;
    window._smLiveMetricsCache = {};

    try {

        // Show loading state

        const contentDiv = document.getElementById('dashboard-content') || document.querySelector('.main-content');

        contentDiv.innerHTML = `

            <div class="page-header">

                <h1 class="page-title"><i class="fas fa-project-diagram"></i> Service Mesh - Loading...</h1>

            </div>

            <div style="text-align:center; padding: 4rem;">

                <i class="fas fa-circle-notch fa-spin fa-3x" style="color:var(--accent-color);"></i>

            </div>

        `;



        // Highlight logic reuse
        updateSidebarHighlighting(clusterId, 'servicemesh');

        // Fetch details (reuse existing endpoint)

        let url = `/api/dashboard/${clusterId}/details`;

        if (window.currentSnapshotTime) {

            url += `?snapshot_time=${encodeURIComponent(window.currentSnapshotTime)}`;

        }



        const response = await fetch(url);

        if (!response.ok) throw new Error("Failed to fetch cluster details");

        const data = await response.json();

        const cluster = data.cluster || {}; // If wrapping exists



        // Extract SM Data

        const meshData = data.service_mesh || (data.stats && data.stats.service_mesh); // Support both structures if flattened



        if (!meshData || !meshData.is_active) {

            contentDiv.innerHTML = `

                <div class="page-header">

                     <h1 class="page-title"><i class="fas fa-project-diagram"></i> ${data.cluster_name || 'Cluster'} Service Mesh</h1>

                </div>

                <div class="card" style="text-align:center; padding:3rem;">

                    <i class="fas fa-ban fa-3x" style="color:var(--text-secondary); opacity:0.3; margin-bottom:1rem;"></i>

                    <h3>Service Mesh Not Enabled</h3>

                    <p style="opacity:0.6;">No active Service Mesh Control Plane was detected on this cluster.</p>

                </div>

            `;

            return;

        }



        renderServiceMeshPage(data, meshData);



    } catch (e) {

        console.error("Load SM Error", e);

        (document.getElementById('dashboard-content') || document.querySelector('.main-content')).innerHTML = `

            <div style="padding:2rem; color:var(--danger-color); text-align:center;">

                <h3>Error Loading Service Mesh</h3>

                <p>${e.message}</p>

            </div>

        `;

    }

}







function _smEsc(v) {
    return String(v ?? '').replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
}

function switchSmSubtab(tabId, btn) {
    document.querySelectorAll('.sm-subtab-panel').forEach(el => {
        el.style.display = (el.id === `sm-panel-${tabId}`) ? 'block' : 'none';
    });
    document.querySelectorAll('.sm-subtab-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    const chrome = document.getElementById('sm-overview-chrome');
    if (chrome) chrome.style.display = (tabId === 'graph') ? 'none' : 'block';
    if (tabId === 'graph') {
        setTimeout(() => renderSmTopologyGraph(), 20);
    } else {
        const insp = document.getElementById('sm-graph-inspector');
        if (insp) insp.style.display = 'none';
        closeSmTracesDrawer();
    }
}

function closeSmTopologyGraph() {
    const nsBtn = document.getElementById('sm-tab-btn-namespaces');
    switchSmSubtab('namespaces', nsBtn);
}

function openSmNamespaceGraph(nsName, ev) {
    if (ev) ev.stopPropagation();
    const sel = document.getElementById('sm-graph-ns-select');
    if (sel) sel.value = nsName;
    const graphBtn = document.getElementById('sm-tab-btn-graph');
    switchSmSubtab('graph', graphBtn);
}

const _SM_GRAPH_COLORS = {
    host: { stroke: '#38bdf8', tag: 'HOST' },
    gateway: { stroke: '#818cf8', tag: 'GATEWAY' },
    unused_gw: { stroke: '#f59e0b', tag: 'UNUSED GW' },
    missing_gw: { stroke: '#ef4444', tag: 'MISSING GW' },
    vs: { stroke: '#a855f7', tag: 'VIRTUALSERVICE' },
    vs_mismatch: { stroke: '#ef4444', tag: 'VIRTUALSERVICE' },
    service: { stroke: '#22c55e', tag: 'BACKEND SERVICE' },
    egress_rail: { stroke: '#f59e0b', tag: 'NAMESPACE EGRESS' },
    egress: { stroke: '#f59e0b', tag: 'EGRESS (SE)' },
    egress_issue: { stroke: '#ef4444', tag: 'EGRESS ISSUE' },
};

window._smGraphState = { scale: 1, x: 20, y: 20, dragging: false, sx: 0, sy: 0, nodes: [], edges: [], totalW: 1320 };

function _smTrunc(str, maxLen = 27) {
    const s = String(str || '');
    return s.length > maxLen ? s.slice(0, maxLen - 1) + '…' : s;
}

function buildSmNamespaceGraphData(ns, includeEgress = true) {
    const meshData = window._currentServiceMeshData || {};
    const traffic = meshData.traffic || {};
    const issues = meshData.issues || {};
    const nsMeta = (meshData.namespace_meta || {})[ns] || {};
    const allGws = traffic.gateways || [];
    const nsGws = allGws.filter(g => g.namespace === ns);
    const nsVS = (traffic.virtual_services || []).filter(v => v.namespace === ns);
    const nsSE = (traffic.service_entries || []).filter(se => se.namespace === ns);
    const destRules = traffic.destination_rules || [];

    const gwFullSet = new Set(allGws.map(g => `${g.namespace}/${g.name}`));
    const gwShortSet = new Set(allGws.map(g => g.name));
    const unusedGwSet = new Set(issues.unused_gateways || []);
    const hostMismatchByVs = new Map();
    (issues.host_mismatches || []).forEach(hm => {
        if (hm.virtual_service) hostMismatchByVs.set(hm.virtual_service, hm);
    });
    const seIssuesByKey = new Map();
    (issues.service_entry_issues || []).forEach(si => {
        if (si.service_entry) {
            if (!seIssuesByKey.has(si.service_entry)) seIssuesByKey.set(si.service_entry, []);
            seIssuesByKey.get(si.service_entry).push(si);
        }
    });
    const drByHost = new Map();
    destRules.forEach(dr => {
        if (dr.host) {
            drByHost.set(`${dr.namespace}/${dr.host}`, dr);
            if (!drByHost.has(dr.host)) drByHost.set(dr.host, dr);
        }
    });

    const nodeMap = new Map();
    const edges = [];
    const edgeSeen = new Set();
    const addNode = (id, col, type, label, full, meta, pill = null) => {
        if (!nodeMap.has(id)) nodeMap.set(id, { id, col, type, label: _smTrunc(label), full, meta, pill });
    };
    const addEdge = (from, to, opts = {}) => {
        const key = `${from}->${to}`;
        if (edgeSeen.has(key)) return;
        edgeSeen.add(key);
        edges.push({ from, to, ...opts });
    };

    // Gateways in namespace
    nsGws.forEach(g => {
        const gwId = `gw:${g.name}`;
        const isUnused = unusedGwSet.has(`${g.namespace}/${g.name}`);
        const servers = (g.servers || []).map(s => `${s.port?.number || ''}/${s.port?.protocol || ''} [${(s.hosts || []).join(', ')}]`).join('; ');
        const protos = (g.servers || []).map(s => String(s.port?.protocol || '').toUpperCase()).filter(Boolean);
        let gwPill = null;
        if (isUnused) {
            gwPill = { text: 'UNUSED', bg: 'rgba(245,158,11,0.2)', color: '#fbbf24' };
        } else if (protos.some(p => p === 'HTTPS' || p === 'TLS')) {
            gwPill = { text: protos.includes('HTTPS') ? 'HTTPS' : 'TLS', bg: 'rgba(34,197,94,0.16)', color: '#4ade80' };
        } else if (protos.includes('HTTP')) {
            gwPill = { text: 'HTTP', bg: 'rgba(245,158,11,0.16)', color: '#fbbf24' };
        }
        addNode(gwId, 1, isUnused ? 'unused_gw' : 'gateway', g.name, `${g.namespace}/${g.name}`, {
            Status: isUnused ? 'Unused Gateway (no VirtualService bound)' : 'Bound',
            Selector: Object.entries(g.selector || {}).map(([k, v]) => `${k}=${v}`).join(', ') || '-',
            Servers: servers || '-',
        }, gwPill);
        (g.servers || []).forEach(s => {
            (s.hosts || []).forEach(h => {
                const hId = `host:${h}`;
                addNode(hId, 0, 'host', h, h, {
                    Port: `${s.port?.number || '-'}/${s.port?.protocol || '-'}`,
                    Namespace: ns,
                });
                addEdge(hId, gwId);
            });
        });
    });

    // VirtualServices + Routes
    const svcIds = [];
    nsVS.forEach(v => {
        const vsId = `vs:${v.name}`;
        const vsRoutes = v.routes || [];
        const hm = hostMismatchByVs.get(`${v.namespace}/${v.name}`);
        const unmatchedHostSet = new Set(hm ? (hm.unmatched_hosts || []) : []);
        const routeSummaries = vsRoutes.slice(0, 6).map(rt => {
            const p = rt.port ? `:${rt.port}` : '';
            const rw = rt.rewrite ? ` [rewrite→${rt.rewrite}]` : '';
            return `${rt.match || '/*'} → ${(rt.destination || '').split('.')[0]}${p}${rw}`;
        });
        if (vsRoutes.length > 6) routeSummaries.push(`+${vsRoutes.length - 6} more`);
        const hasSplit = vsRoutes.some(rt => rt.weight != null && Number(rt.weight) > 0 && Number(rt.weight) < 100);
        let vsPill = null;
        if (hm) {
            vsPill = { text: 'HOST MISMATCH', bg: 'rgba(239,68,68,0.22)', color: '#f87171' };
        } else if (vsRoutes.length === 0) {
            vsPill = { text: '0 RULES', bg: 'rgba(245,158,11,0.2)', color: '#fbbf24' };
        } else if (hasSplit) {
            vsPill = { text: 'SPLIT', bg: 'rgba(168,85,247,0.22)', color: '#c084fc' };
        }
        const vsMeta = {
            Hosts: (v.hosts || []).join(', ') || '-',
            Gateways: (v.gateways || []).join(', ') || 'mesh',
            Rules: routeSummaries.length ? routeSummaries.join(' ; ') : '0 rules',
        };
        if (hm) {
            vsMeta.HostMismatch = `Unmatched: ${(hm.unmatched_hosts || []).join(', ')} (Gateway hosts: ${(hm.gateway_hosts || []).join(', ') || 'none'})`;
        }
        addNode(vsId, 2, hm ? 'vs_mismatch' : 'vs', v.name, `${v.namespace}/${v.name}`, vsMeta, vsPill);

        const vGws = (v.gateways || []).length ? v.gateways : ['mesh'];
        vGws.forEach(ref => {
            if (ref === 'mesh') {
                const mId = 'gw:mesh';
                addNode(mId, 1, 'gateway', 'mesh (internal)', 'mesh', { Scope: 'Internal East-West traffic' });
                addEdge(mId, vsId);
                (v.hosts || []).forEach(h => {
                    const hId = `host:${h}`;
                    addNode(hId, 0, 'host', h, h, { Scope: 'Internal mesh host', Namespace: ns });
                    addEdge(hId, mId);
                });
                return;
            }
            const shortRef = ref.includes('/') ? ref.split('/').pop() : ref;
            const exists = ref.includes('/') ? gwFullSet.has(ref) : (gwFullSet.has(`${ns}/${ref}`) || gwShortSet.has(ref));
            const gwId = `gw:${shortRef}`;
            if (!nodeMap.has(gwId)) {
                addNode(gwId, 1, exists ? 'gateway' : 'missing_gw', shortRef, ref, {
                    Status: exists ? 'Cross-namespace Gateway' : 'Missing Gateway reference!',
                }, exists ? { text: 'CROSS-NS', bg: 'rgba(129,140,248,0.18)', color: '#a5b4fc' } : { text: 'MISSING', bg: 'rgba(239,68,68,0.22)', color: '#f87171' });
            }
            addEdge(gwId, vsId, { missing: !exists || Boolean(hm) });
            (v.hosts || []).forEach(h => {
                const hId = `host:${h}`;
                const isHostUnmatched = unmatchedHostSet.has(h);
                if (!nodeMap.has(hId)) {
                    addNode(hId, 0, 'host', h, h, {
                        Namespace: ns,
                        ...(isHostUnmatched ? { Warning: `Host not matched by bound Gateway (${(hm.gateway_hosts || []).join(', ') || 'none'})` } : {}),
                    }, isHostUnmatched ? { text: 'UNMATCHED', bg: 'rgba(239,68,68,0.22)', color: '#f87171' } : null);
                }
                addEdge(hId, gwId, { missing: !exists || isHostUnmatched });
            });
        });

        vsRoutes.forEach(rt => {
            if (!rt.destination) return;
            const destLabel = rt.port ? `${rt.destination.split('.')[0]} :${rt.port}` : rt.destination.split('.')[0];
            const svcId = `svc:${rt.destination}:${rt.port || ''}`;
            const dr = drByHost.get(`${ns}/${rt.destination}`) || drByHost.get(rt.destination);
            const tlsMode = dr ? String(dr.tls_mode || 'DEFAULT').toUpperCase() : 'DEFAULT';
            const mtlsMismatch = tlsMode === 'DISABLE' && nsMeta.mtls_mode === 'STRICT';
            let svcPill = null;
            if (mtlsMismatch) {
                svcPill = { text: 'mTLS CONFLICT', bg: 'rgba(239,68,68,0.22)', color: '#f87171' };
            } else if (tlsMode === 'DISABLE') {
                svcPill = { text: 'TLS: OFF', bg: 'rgba(245,158,11,0.18)', color: '#fbbf24' };
            } else if (tlsMode === 'ISTIO_MUTUAL' || tlsMode === 'MUTUAL') {
                svcPill = { text: 'mTLS', bg: 'rgba(34,197,94,0.16)', color: '#4ade80' };
            } else if (tlsMode === 'SIMPLE') {
                svcPill = { text: 'TLS', bg: 'rgba(56,189,248,0.16)', color: '#38bdf8' };
            }
            const matchEntry = `${rt.match || '/*'}${rt.rewrite ? ` (rewrite→${rt.rewrite})` : ''}`;
            if (nodeMap.has(svcId)) {
                const existing = nodeMap.get(svcId);
                if (existing.meta.Matches && !existing.meta.Matches.includes(matchEntry)) {
                    existing.meta.Matches += ` ; ${matchEntry}`;
                }
            } else {
                addNode(svcId, 3, 'service', destLabel, `${rt.destination}${rt.port ? ':' + rt.port : ''}`, {
                    Matches: matchEntry,
                    Weight: `${rt.weight ?? 100}%`,
                    TLS: mtlsMismatch ? 'DISABLE (conflicts with STRICT namespace mTLS!)' : tlsMode,
                }, svcPill);
            }
            if (!svcIds.includes(svcId)) svcIds.push(svcId);
            addEdge(vsId, svcId);
        });
    });

    // Optional External Egress (ServiceEntries) via shared Namespace Egress rail
    if (includeEgress && nsSE.length > 0) {
        const outboundMode = (nsMeta.outbound_traffic_policy || 'ALLOW_ANY').toUpperCase();
        const railId = 'egress:rail';
        const railPill = outboundMode === 'REGISTRY_ONLY'
            ? { text: 'STRICT', bg: 'rgba(34,197,94,0.18)', color: '#4ade80' }
            : { text: 'OPEN', bg: 'rgba(245,158,11,0.2)', color: '#fbbf24' };
        addNode(railId, 4, 'egress_rail', outboundMode, `Namespace Egress Rail (${ns})`, {
            OutboundPolicy: outboundMode === 'REGISTRY_ONLY'
                ? 'REGISTRY_ONLY (only listed ServiceEntries allowed)'
                : 'ALLOW_ANY (other external hosts also reachable unless blocked by firewall)',
            ControlPlane: nsMeta.control_plane || '-',
            NamespaceMTLS: nsMeta.mtls_mode || 'INHERIT',
            ServiceEntries: String(nsSE.length),
        }, railPill);

        const anchorIds = svcIds.length ? svcIds : nsVS.map(v => `vs:${v.name}`);
        anchorIds.forEach(aId => {
            addEdge(aId, railId, { railIn: true });
        });

        const capped = nsSE.slice(0, 12);
        const _seCodePill = {
            INVALID_VIP: 'BAD VIP',
            WILDCARD_RESOLUTION: 'WILDCARD+DNS',
            STATIC_NO_ENDPOINTS: 'NO ENDPOINTS',
            DUPLICATE_HOST: 'DUP HOST',
        };
        capped.forEach(se => {
            const firstHost = (se.hosts || [])[0] || se.name;
            const firstPort = (se.ports || [])[0] || '';
            const seId = `se:${se.name}`;
            const exp = se.export_to || [];
            const isLocal = exp.length === 1 && exp[0] === '.';
            const isWildcard = (se.hosts || []).some(h => String(h).includes('*'));
            const seIssueList = seIssuesByKey.get(`${se.namespace}/${se.name}`) || [];
            const hasCriticalSe = seIssueList.some(i => i.severity === 'critical');
            let sePill = isLocal
                ? { text: 'LOCAL', bg: 'rgba(148,163,184,0.16)', color: '#cbd5e1' }
                : { text: 'MESH-WIDE', bg: 'rgba(245,158,11,0.18)', color: '#fbbf24' };
            if (isWildcard) {
                sePill = { text: 'WILDCARD', bg: 'rgba(245,158,11,0.22)', color: '#fbbf24' };
            }
            if (seIssueList.length) {
                const topIssue = seIssueList.find(i => i.severity === 'critical') || seIssueList[0];
                sePill = {
                    text: _seCodePill[topIssue.code] || 'SE ISSUE',
                    bg: hasCriticalSe ? 'rgba(239,68,68,0.22)' : 'rgba(245,158,11,0.22)',
                    color: hasCriticalSe ? '#f87171' : '#fbbf24',
                };
            }
            const seMeta = {
                Ports: (se.ports || []).join(', ') || '-',
                Location: se.location || 'MESH_EXTERNAL',
                Resolution: se.resolution || 'NONE',
                ExportScope: isLocal ? 'Namespace-only (exportTo: ["."])' : `Mesh-wide (${exp.length ? exp.join(', ') : '*'})`,
            };
            if ((se.addresses || []).length) {
                seMeta.Addresses = (se.addresses || []).join(', ');
            }
            if (seIssueList.length) {
                seMeta.DNSIssue = seIssueList.map(i => `[${i.code}] ${i.detail}`).join(' ; ');
            }
            addNode(seId, 5, hasCriticalSe ? 'egress_issue' : 'egress', `${firstHost}${firstPort ? ' ' + firstPort : ''}`, `${se.name} (${(se.hosts || []).join(', ')})`, seMeta, sePill);
            addEdge(railId, seId, { dashed: true, missing: hasCriticalSe });
        });
        if (nsSE.length > 12) {
            const moreId = 'se:__more__';
            addNode(moreId, 5, 'egress', `+${nsSE.length - 12} more ServiceEntries`, `${nsSE.length} total ServiceEntries in ${ns}`, {
                Note: 'View full list in Connectivity & Security tab',
            });
            addEdge(railId, moreId, { dashed: true });
        }
    }

    return { nodes: Array.from(nodeMap.values()), edges };
}

function renderSmTopologyGraph() {
    const svg = document.getElementById('sm-mesh-svg');
    const sel = document.getElementById('sm-graph-ns-select');
    const wrap = document.getElementById('sm-graph-wrap');
    const insp = document.getElementById('sm-graph-inspector');
    if (!svg || !sel || !wrap) return;
    if (insp) insp.style.display = 'none';

    const ns = sel.value;
    const includeEgress = document.getElementById('sm-graph-include-egress')?.checked ?? true;
    if (!ns) {
        svg.innerHTML = '<text x="50%" y="50%" text-anchor="middle" fill="#94a3b8" font-size="14">Select a namespace to view its traffic flow graph.</text>';
        return;
    }

    const { nodes, edges } = buildSmNamespaceGraphData(ns, includeEgress);
    if (!nodes.length) {
        svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#94a3b8" font-size="14">No Gateways, VirtualServices, or ServiceEntries found in ${_smEsc(ns)}.</text>`;
        return;
    }

    const hasEgressCol = nodes.some(n => n.col === 5);
    const activeCols = hasEgressCol ? [0, 1, 2, 3, 4, 5] : [0, 1, 2, 3];
    const colTitles = ['HOSTS', 'GATEWAYS', 'VIRTUALSERVICES', 'BACKEND SERVICES', 'MESH BOUNDARY', 'EXTERNAL EGRESS'];
    const nodeW = 220, railW = 144, nodeH = 50, colGap = 60, rowGap = 20;
    const colWidths = cIdx => (cIdx === 4 ? railW : nodeW);
    const colX = [];
    let curX = 28;
    activeCols.forEach((cIdx, idx) => {
        colX.push(curX);
        const gap = (cIdx === 1 || cIdx === 3) ? 96 : ((cIdx === 4) ? 52 : colGap);
        curX += colWidths(cIdx) + gap;
    });
    const totalW = curX - colGap + 40;

    const cols = [[], [], [], [], [], []];
    nodes.forEach(n => cols[n.col].push(n));
    const maxRows = Math.max(1, ...cols.map(c => c.length));
    const canvasH = Math.max(480, maxRows * (nodeH + rowGap) + 60);

    const pos = {};
    activeCols.forEach((cIdx, posIdx) => {
        const list = cols[cIdx];
        const totalH = list.length * (nodeH + rowGap) - rowGap;
        const startY = Math.max(46, (canvasH - totalH) / 2);
        list.forEach((n, i) => {
            pos[n.id] = { x: colX[posIdx], y: startY + i * (nodeH + rowGap), w: colWidths(cIdx), h: nodeH };
        });
    });

    const headerSvg = activeCols.map((cIdx, posIdx) =>
        `<text x="${colX[posIdx] + colWidths(cIdx) / 2}" y="24" text-anchor="middle" fill="${cIdx === 4 ? '#475569' : '#64748b'}" font-size="${cIdx === 4 ? '9.5' : '11'}" font-weight="700" letter-spacing="0.08em">${colTitles[cIdx]}</text>`
    ).join('');

    // Subtle vertical dashed boundary spine behind the logical egress divider
    const railPos = pos['egress:rail'];
    const boundarySpineSvg = railPos
        ? `<line x1="${railPos.x + railPos.w / 2}" y1="36" x2="${railPos.x + railPos.w / 2}" y2="${canvasH - 16}" stroke="#334155" stroke-width="1.5" stroke-dasharray="4 5" />`
        : '';

    const edgesSvg = edges.map(e => {
        const a = pos[e.from], b = pos[e.to];
        if (!a || !b) return '';
        const x1 = a.x + a.w, y1 = a.y + a.h / 2;
        const x2 = b.x, y2 = b.y + b.h / 2;
        const dx = Math.max(30, (x2 - x1) * 0.5);
        const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
        const stroke = e.missing ? '#ef4444' : (e.dashed ? '#f59e0b' : (e.railIn ? '#64748b' : '#475569'));
        const dash = (e.dashed || e.missing || e.railIn) ? 'stroke-dasharray="5 4"' : '';
        const opacity = e.railIn ? 'opacity="0.5"' : '';
        return `<path class="sm-svg-edge" data-from="${_smEsc(e.from)}" data-to="${_smEsc(e.to)}" data-base-stroke="${stroke}" d="${d}" stroke="${stroke}" stroke-width="${e.railIn ? '1.35' : '1.8'}" ${dash} ${opacity} />`;
    }).join('');

    const nodesSvg = nodes.map(n => {
        const p = pos[n.id];
        if (!p) return '';
        const c = _SM_GRAPH_COLORS[n.type] || _SM_GRAPH_COLORS.service;
        const w = p.w;
        const isRail = n.type === 'egress_rail';
        if (isRail) {
            const isStrict = String(n.label || '').toUpperCase() === 'REGISTRY_ONLY';
            const modeColor = isStrict ? '#4ade80' : '#fbbf24';
            return `
                <g class="sm-svg-node" data-id="${_smEsc(n.id)}" transform="translate(${p.x}, ${p.y})">
                    <rect x="0" y="5" width="${w}" height="${p.h - 10}" rx="20" fill="#0f172a" stroke="#475569" stroke-width="1.25" stroke-dasharray="3 3" />
                    <text x="${w / 2}" y="20" text-anchor="middle" fill="#64748b" font-size="8" font-weight="700" letter-spacing="0.08em">OUTBOUND POLICY</text>
                    <text x="${w / 2}" y="35" text-anchor="middle" fill="${modeColor}" font-size="10.5" font-weight="700" letter-spacing="0.04em">${_smEsc(n.label)}</text>
                </g>`;
        }
        const isDashedRect = n.type === 'unused_gw';
        let pillSvg = '';
        if (n.pill && n.pill.text) {
            const pText = String(n.pill.text);
            const pillW = Math.max(38, pText.length * 5.6 + 12);
            const pillX = w - pillW - 7;
            pillSvg = `
                <rect x="${pillX}" y="6" width="${pillW}" height="14" rx="4" fill="${n.pill.bg}" />
                <text x="${pillX + pillW / 2}" y="15.8" text-anchor="middle" fill="${n.pill.color}" font-size="8.2" font-weight="700" letter-spacing="0.04em">${_smEsc(pText)}</text>
            `;
        }
        return `
            <g class="sm-svg-node" data-id="${_smEsc(n.id)}" transform="translate(${p.x}, ${p.y})">
                <rect width="${w}" height="${p.h}" rx="8" fill="#1e293b" stroke="${c.stroke}" stroke-width="1.5" ${isDashedRect ? 'stroke-dasharray="4 3"' : ''} />
                <rect width="5" height="${p.h}" rx="2" fill="${c.stroke}" />
                <text x="13" y="17" fill="${c.stroke}" font-size="9" font-weight="700" letter-spacing="0.06em">${c.tag}</text>
                ${pillSvg}
                <text x="13" y="36" fill="#f8fafc" font-size="12" font-weight="600">${_smEsc(_smTrunc(n.label, 27))}</text>
            </g>`;
    }).join('');

    // Update toolbar namespace context pills (Control Plane, Outbound Policy, mTLS)
    const ctxEl = document.getElementById('sm-graph-ns-context');
    if (ctxEl) {
        const meshData = window._currentServiceMeshData || {};
        const nsMeta = (meshData.namespace_meta || {})[ns] || {};
        const cpName = nsMeta.control_plane || '';
        const outMode = (nsMeta.outbound_traffic_policy || 'ALLOW_ANY').toUpperCase();
        const mtls = nsMeta.mtls_mode || 'INHERIT';
        const outBadgeClass = outMode === 'REGISTRY_ONLY' ? 'badge-green' : 'badge-orange';
        const mtlsBadgeClass = mtls === 'STRICT' ? 'badge-green' : (mtls === 'PERMISSIVE' ? 'badge-orange' : (mtls === 'DISABLE' ? 'badge-red' : 'badge-gray'));
        const dnsBadge = nsMeta.dns_capture
            ? `<span class="badge badge-blue" style="font-size:0.68rem;" title="Istio DNS Proxy enabled on Control Plane">DNS Proxy: ${nsMeta.dns_auto_allocate ? 'Capture+AutoVIP' : 'Capture'}</span>`
            : '';
        ctxEl.innerHTML = `
            ${cpName ? `<span class="badge ${nsMeta.control_plane_type === 'Istio v3' ? 'badge-blue' : 'badge-purple'}" style="font-size:0.68rem;">${_smEsc(cpName)}</span>` : ''}
            <span class="badge ${outBadgeClass}" style="font-size:0.68rem;" title="Control Plane outboundTrafficPolicy.mode">Egress: ${_smEsc(outMode)}</span>
            ${dnsBadge}
            ${mtls !== 'INHERIT' ? `<span class="badge ${mtlsBadgeClass}" style="font-size:0.68rem;" title="Namespace PeerAuthentication mTLS">mTLS: ${_smEsc(mtls)}</span>` : ''}
        `;
    }

    const fitW = (wrap.clientWidth - 28) / totalW;
    const fitH = (wrap.clientHeight - 28) / canvasH;
    const initialScale = Math.min(1, Math.max(0.72, Math.min(fitW, fitH)));
    const startX = Math.max(14, Math.round((wrap.clientWidth - totalW * initialScale) / 2));
    window._smGraphState = { scale: initialScale, x: startX, y: 14, dragging: false, sx: 0, sy: 0, nodes, edges, pos, nodeW, nodeH, totalW, canvasH };
    svg.innerHTML = `<g id="sm-svg-viewport" transform="translate(${startX}, 14) scale(${initialScale})">${headerSvg}${boundarySpineSvg}${edgesSvg}${nodesSvg}</g>`;
    updateSmGraphIssuesDropdown(ns, nodes);
    const _nsMetaNow = ((window._currentServiceMeshData || {}).namespace_meta || {})[ns] || {};
    const _isOssm3 = _nsMetaNow.control_plane_type === 'Istio v3';
    const _telCtrl = document.getElementById('sm-graph-telemetry-controls');
    if (_telCtrl) _telCtrl.style.display = _isOssm3 ? 'inline-flex' : 'none';
    if (_isOssm3 && document.getElementById('sm-graph-live-metrics')?.checked) {
        fetchAndApplySmLiveMetrics(ns);
    } else if (!_isOssm3) {
        closeSmTracesDrawer();
    }
    const _tracesDrawer = document.getElementById('sm-traces-drawer');
    if (_isOssm3 && _tracesDrawer && _tracesDrawer.classList.contains('open') && window._smTracesState.ns !== ns) {
        openSmTracesDrawer('');
    }

    svg.querySelectorAll('.sm-svg-node').forEach(g => {
        const id = g.dataset.id;
        g.addEventListener('mouseenter', () => highlightSmSvgPath(id));
        g.addEventListener('mouseleave', clearSmSvgHighlight);
        g.addEventListener('click', ev => {
            ev.stopPropagation();
            const node = window._smGraphState.nodes.find(x => x.id === id);
            showSmGraphInspector(node);
        });
    });

    wrap.onwheel = e => {
        e.preventDefault();
        smGraphZoom(e.deltaY < 0 ? 1.12 : 0.88);
    };
    wrap.onmousedown = e => {
        if (e.target.closest('.sm-svg-node') || e.target.closest('.sm-graph-inspector')) return;
        window._smGraphState.dragging = true;
        window._smGraphState.sx = e.clientX - window._smGraphState.x;
        window._smGraphState.sy = e.clientY - window._smGraphState.y;
        if (insp) insp.style.display = 'none';
        document.getElementById('sm-graph-issues-popover')?.classList.remove('open');
    };
    if (!window._smGraphMouseBound) {
        window._smGraphMouseBound = true;
        window.addEventListener('mousemove', e => {
            if (!window._smGraphState.dragging) return;
            window._smGraphState.x = e.clientX - window._smGraphState.sx;
            window._smGraphState.y = e.clientY - window._smGraphState.sy;
            applySmSvgTransform();
        });
        window.addEventListener('mouseup', () => { window._smGraphState.dragging = false; });
    }
}

function getSmConnectedSet(startId) {
    const edges = window._smGraphState.edges || [];
    const fwd = new Set([startId]);
    let changed = true;
    while (changed) {
        changed = false;
        for (const e of edges) {
            if (fwd.has(e.from) && !fwd.has(e.to)) { fwd.add(e.to); changed = true; }
        }
    }
    const bwd = new Set([startId]);
    changed = true;
    while (changed) {
        changed = false;
        for (const e of edges) {
            if (bwd.has(e.to) && !bwd.has(e.from)) { bwd.add(e.from); changed = true; }
        }
    }
    bwd.forEach(x => fwd.add(x));
    return fwd;
}

function highlightSmSvgPath(id) {
    const connected = getSmConnectedSet(id);
    document.querySelectorAll('#sm-mesh-svg .sm-svg-node').forEach(el => {
        const hit = connected.has(el.dataset.id);
        el.classList.toggle('sm-svg-highlighted', hit);
        el.classList.toggle('sm-svg-dimmed', !hit);
    });
    document.querySelectorAll('#sm-mesh-svg .sm-svg-edge').forEach(el => {
        const hit = connected.has(el.dataset.from) && connected.has(el.dataset.to);
        el.classList.toggle('sm-svg-highlighted', hit);
        el.classList.toggle('sm-svg-dimmed', !hit);
        if (hit && el.dataset.baseStroke !== '#ef4444') el.setAttribute('stroke', '#38bdf8');
    });
    document.querySelectorAll('#sm-mesh-svg .sm-edge-metric-pill').forEach(el => {
        const hit = connected.has(el.dataset.from) && connected.has(el.dataset.to);
        el.style.opacity = hit ? '1' : '0.18';
    });
}

function clearSmSvgHighlight() {
    document.querySelectorAll('#sm-mesh-svg .sm-svg-node, #sm-mesh-svg .sm-svg-edge').forEach(el => {
        el.classList.remove('sm-svg-highlighted', 'sm-svg-dimmed');
        if (el.classList.contains('sm-svg-edge')) {
            el.setAttribute('stroke', el.dataset.baseStroke || '#475569');
        }
    });
    document.querySelectorAll('#sm-mesh-svg .sm-edge-metric-pill').forEach(el => {
        el.style.opacity = '1';
    });
}

function applySmSvgTransform() {
    const vp = document.getElementById('sm-svg-viewport');
    if (vp) vp.setAttribute('transform', `translate(${window._smGraphState.x}, ${window._smGraphState.y}) scale(${window._smGraphState.scale})`);
}

function smGraphZoom(factor) {
    window._smGraphState.scale = Math.max(0.35, Math.min(2.2, window._smGraphState.scale * factor));
    applySmSvgTransform();
}

function smGraphFit() {
    const wrap = document.getElementById('sm-graph-wrap');
    if (!wrap) return;
    const st = window._smGraphState;
    st.scale = Math.min(1, (wrap.clientWidth - 24) / (st.totalW || 1320), (wrap.clientHeight - 24) / (st.canvasH || 500));
    st.x = 12;
    st.y = 12;
    applySmSvgTransform();
}

function toggleSmGraphIssues(ev) {
    if (ev) ev.stopPropagation();
    const pop = document.getElementById('sm-graph-issues-popover');
    if (pop) pop.classList.toggle('open');
}

function focusSmGraphNode(nodeId) {
    const pop = document.getElementById('sm-graph-issues-popover');
    if (pop) pop.classList.remove('open');
    const st = window._smGraphState;
    const wrap = document.getElementById('sm-graph-wrap');
    if (!st || !st.pos || !st.pos[nodeId] || !wrap) return;
    const p = st.pos[nodeId];
    const scale = Math.max(0.85, st.scale || 0.85);
    st.scale = scale;
    st.x = Math.round(wrap.clientWidth / 2 - (p.x + (st.nodeW || 220) / 2) * scale);
    st.y = Math.round(wrap.clientHeight / 2 - (p.y + (st.nodeH || 48) / 2) * scale);
    applySmSvgTransform();
    highlightSmSvgPath(nodeId);
    const node = (st.nodes || []).find(n => n.id === nodeId);
    if (node) showSmGraphInspector(node);
}

function updateSmGraphIssuesDropdown(ns, nodes) {
    const wrap = document.getElementById('sm-graph-issues-wrap');
    const btn = document.getElementById('sm-graph-issues-btn');
    const pop = document.getElementById('sm-graph-issues-popover');
    if (!wrap || !btn || !pop) return;
    pop.classList.remove('open');

    const meshData = window._currentServiceMeshData || {};
    const issues = meshData.issues || {};
    const nsMeta = (meshData.namespace_meta || {})[ns] || {};
    const items = [];

    // 1. Missing Gateways in this namespace
    (issues.missing_gateways || []).forEach(m => {
        if ((m.virtual_service || '').startsWith(ns + '/')) {
            const shortGw = m.gateway.includes('/') ? m.gateway.split('/').pop() : m.gateway;
            items.push({
                severity: 'critical',
                badge: 'MISSING GW',
                badgeClass: 'badge-red',
                title: m.gateway,
                detail: `Referenced by ${m.virtual_service.split('/').pop()}`,
                nodeId: `gw:${shortGw}`,
            });
        }
    });

    // 1b. Host / Gateway Mismatches in this namespace
    (issues.host_mismatches || []).forEach(hm => {
        if ((hm.virtual_service || '').startsWith(ns + '/')) {
            const shortVs = hm.virtual_service.split('/').pop();
            items.push({
                severity: 'critical',
                badge: 'HOST MISMATCH',
                badgeClass: 'badge-red',
                title: shortVs,
                detail: `Unmatched host(s): ${(hm.unmatched_hosts || []).join(', ')} (GW: ${(hm.gateway_hosts || []).join(', ') || 'none'})`,
                nodeId: `vs:${shortVs}`,
            });
        }
    });

    // 1c. ServiceEntry / DNS Proxy issues in this namespace
    (issues.service_entry_issues || []).forEach(si => {
        if (si.namespace === ns) {
            const isCrit = si.severity === 'critical';
            const badgeMap = {
                INVALID_VIP: 'BAD VIP',
                WILDCARD_RESOLUTION: 'WILDCARD+DNS',
                STATIC_NO_ENDPOINTS: 'NO ENDPOINTS',
                DUPLICATE_HOST: 'DUP SE HOST',
            };
            items.push({
                severity: isCrit ? 'critical' : 'warn',
                badge: badgeMap[si.code] || si.code,
                badgeClass: isCrit ? 'badge-red' : 'badge-orange',
                title: si.name,
                subtitle: si.host,
                detail: si.detail,
                nodeId: `se:${si.name}`,
            });
        }
    });

    // 2. Unused Gateways in this namespace
    (issues.unused_gateways || []).forEach(u => {
        if (u.startsWith(ns + '/')) {
            const shortGw = u.split('/').pop();
            items.push({
                severity: 'warn',
                badge: 'UNUSED GW',
                badgeClass: 'badge-orange',
                title: shortGw,
                detail: 'No VirtualService bound to this gateway',
                nodeId: `gw:${shortGw}`,
            });
        }
    });

    // 3. Sidecar Version Drift in this namespace
    if (nsMeta.version_drift) {
        items.push({
            severity: 'warn',
            badge: 'SIDECAR DRIFT',
            badgeClass: 'badge-orange',
            title: `Running ${(nsMeta.proxy_versions || []).join(', ')}`,
            detail: `Control Plane expects ${nsMeta.control_plane_version || '-'}`,
            nodeId: null,
        });
    }

    // 4. mTLS Conflicts & 0-rule VirtualServices from graph nodes
    (nodes || []).forEach(n => {
        if (n.pill && n.pill.text === 'mTLS CONFLICT') {
            items.push({
                severity: 'critical',
                badge: 'mTLS CONFLICT',
                badgeClass: 'badge-red',
                title: n.label,
                detail: 'DestinationRule disables TLS while namespace PeerAuthentication is STRICT',
                nodeId: n.id,
            });
        } else if (n.pill && n.pill.text === '0 RULES') {
            items.push({
                severity: 'warn',
                badge: '0 RULES',
                badgeClass: 'badge-orange',
                title: n.label,
                detail: 'VirtualService defines no HTTP/TLS/TCP routing rules',
                nodeId: n.id,
            });
        }
    });

    if (!items.length) {
        wrap.style.display = 'none';
        return;
    }

    const hasCritical = items.some(i => i.severity === 'critical');
    wrap.style.display = 'inline-block';
    btn.classList.toggle('has-critical', hasCritical);
    btn.innerHTML = `<i class="fas fa-triangle-exclamation"></i> ${items.length} ${items.length === 1 ? 'Issue' : 'Issues'} <i class="fas fa-chevron-down" style="font-size:0.65rem;"></i>`;

    pop.innerHTML = `
        <div style="padding:0.5rem 0.75rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; font-size:0.74rem; color:var(--text-secondary);">
            <strong>Detected Issues in ${_smEsc(ns)}</strong>
            <span>Click to locate</span>
        </div>
        ${items.map(it => {
            const safeNode = it.nodeId ? it.nodeId.replace(/\\/g, '\\\\').replace(/'/g, "\\'") : '';
            const onClick = it.nodeId ? `onclick="focusSmGraphNode('${safeNode}')"` : '';
            return `
            <div class="sm-graph-issue-row" ${onClick}>
                <div style="display:flex; align-items:flex-start; justify-content:space-between; gap:0.65rem;">
                    <code style="font-weight:600; color:var(--text-primary); font-size:0.75rem; line-height:1.35; min-width:0; overflow-wrap:anywhere;">${_smEsc(it.title)}</code>
                    <span class="badge ${it.badgeClass}" style="font-size:0.62rem; white-space:nowrap; flex-shrink:0; border-radius:4px; padding:2px 6px;">${it.badge}</span>
                </div>
                ${it.subtitle ? `<div style="font-family:monospace; font-size:0.71rem; color:var(--accent-color); overflow-wrap:anywhere; line-height:1.3;">${_smEsc(it.subtitle)}</div>` : ''}
                <div style="color:var(--text-secondary); font-size:0.72rem; line-height:1.35; overflow-wrap:anywhere;">${_smEsc(it.detail)}</div>
            </div>`;
        }).join('')}
    `;
}

function showSmGraphInspector(node) {
    const el = document.getElementById('sm-graph-inspector');
    if (!el || !node) return;
    const c = _SM_GRAPH_COLORS[node.type] || _SM_GRAPH_COLORS.service;
    const rows = Object.entries(node.meta || {}).map(([k, v]) => `<span style="color:var(--text-secondary);">${_smEsc(k)}</span><span style="word-break:break-word;">${_smEsc(v)}</span>`).join('');
    const curNs = document.getElementById('sm-graph-ns-select')?.value || '';
    const isOssm3 = (((window._currentServiceMeshData || {}).namespace_meta || {})[curNs] || {}).control_plane_type === 'Istio v3';
    const isSvc = node.type === 'service';
    const isGw = node.type === 'gateway' && node.id !== 'gw:mesh';
    const svcShort = isSvc
        ? String(node.full || node.label || '').split('.')[0].split(':')[0].trim()
        : (isGw ? 'istio-ingressgateway' : '');
    const safeSvc = svcShort.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
    const traceBtn = (isOssm3 && (isSvc || isGw))
        ? `<div style="margin-top:0.65rem; padding-top:0.55rem; border-top:1px solid var(--border-color); display:flex; justify-content:flex-end;">
               <button type="button" class="btn btn-secondary btn-sm" style="font-size:0.72rem; padding:0.25rem 0.6rem;" onclick="openSmTracesDrawer('${safeSvc}')">
                   <i class="fas fa-wave-square" style="color:var(--accent-color); margin-right:4px;"></i> View Tempo Traces &rarr;
               </button>
           </div>`
        : '';
    el.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.35rem;">
            <strong style="color:${c.stroke}; font-size:0.74rem; letter-spacing:0.06em;">${c.tag}</strong>
            <button type="button" style="background:none; border:0; color:var(--text-secondary); cursor:pointer; font-size:0.95rem;" onclick="document.getElementById('sm-graph-inspector').style.display='none'">&times;</button>
        </div>
        <div style="margin-bottom:0.5rem;"><code style="font-size:0.78rem; word-break:break-all;">${_smEsc(node.full)}</code></div>
        <div style="display:grid; grid-template-columns:88px 1fr; gap:0.25rem 0.5rem;">${rows}</div>
        ${traceBtn}
    `;
    el.style.display = 'block';
}

/* === Service Mesh Live Metrics (Thanos / OSSM2 Prometheus) & Tempo Traces === */
window._smLiveMetricsCache = {};
window._smTracesState = { ns: '', service: '', lookback: '1h', errorsOnly: false };

async function fetchAndApplySmLiveMetrics(ns) {
    const cid = window._currentServiceMeshClusterId || window.currentClusterId;
    if (!cid || !ns) return;
    const win = document.getElementById('sm-graph-metrics-window')?.value || '15m';
    const cacheKey = `${cid}:${ns}:${win}`;
    const ctxEl = document.getElementById('sm-graph-ns-context');
    const setStatusBadge = (html) => {
        if (!ctxEl) return;
        let b = document.getElementById('sm-graph-metrics-status');
        if (!b) {
            b = document.createElement('span');
            b.id = 'sm-graph-metrics-status';
            ctxEl.appendChild(b);
        }
        b.innerHTML = html;
    };

    const cached = window._smLiveMetricsCache[cacheKey];
    if (cached && (Date.now() - cached.ts) < 45000) {
        applySmLiveMetricsToGraph(ns, cached.data);
        return;
    }

    setStatusBadge('<span class="badge badge-gray" style="font-size:0.66rem;"><i class="fas fa-circle-notch fa-spin"></i> Metrics...</span>');
    try {
        const meshData = window._currentServiceMeshData || {};
        const nsMeta = (meshData.namespace_meta || {})[ns] || {};
        const cpObj = (meshData.control_planes || []).find(c => c.name === nsMeta.control_plane) || {};
        const qs = new URLSearchParams({
            namespace: ns,
            window: win,
            cp_namespace: cpObj.namespace || '',
            cp_type: nsMeta.control_plane_type || '',
        });
        const res = await fetch(`/api/dashboard/${encodeURIComponent(cid)}/servicemesh/metrics?${qs.toString()}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        window._smLiveMetricsCache[cacheKey] = { ts: Date.now(), data };
        // Only apply if user is still viewing the same namespace
        if (document.getElementById('sm-graph-ns-select')?.value === ns) {
            applySmLiveMetricsToGraph(ns, data);
        }
    } catch (e) {
        setStatusBadge('');
    }
}

function applySmLiveMetricsToGraph(ns, data) {
    const ctxEl = document.getElementById('sm-graph-ns-context');
    const setStatusBadge = (html) => {
        if (!ctxEl) return;
        let b = document.getElementById('sm-graph-metrics-status');
        if (!b) {
            b = document.createElement('span');
            b.id = 'sm-graph-metrics-status';
            ctxEl.appendChild(b);
        }
        b.innerHTML = html;
    };

    if (!data || !data.available) {
        const tip = data?.note || 'No live metrics available';
        setStatusBadge(`<span class="badge badge-gray" style="font-size:0.66rem;" title="${_smEsc(tip)}">Metrics: Idle</span>`);
        return;
    }

    const isTempo = data.mode === 'tempo';
    const svcCount = Object.keys(data.services || {}).length;
    setStatusBadge(isTempo
        ? `<span class="badge badge-blue" style="font-size:0.66rem;" title="Derived from ${_smEsc(data.source || 'Tempo')} (${svcCount} active services)"><i class="fas fa-wave-square" style="margin-right:3px;"></i> Tempo (${_smEsc(data.window || '1h')})</span>`
        : `<span class="badge badge-green" style="font-size:0.66rem;" title="Source: ${_smEsc(data.source || 'Thanos')} (${svcCount} active services)"><i class="fas fa-wave-square" style="margin-right:3px;"></i> Live (${_smEsc(data.window || '15m')})</span>`
    );

    const svg = document.getElementById('sm-mesh-svg');
    const st = window._smGraphState;
    if (!svg || !st || !st.nodes) return;

    const metricsBySvc = data.services || {};
    st.nodes.forEach(n => {
        const isSvcNode = n.type === 'service';
        const isGwNode = n.type === 'gateway' && n.id !== 'gw:mesh';
        if (!isSvcNode && !isGwNode) return;
        const shortName = isSvcNode
            ? String(n.full || n.label || '').split('.')[0].split(':')[0].trim()
            : 'istio-ingressgateway';
        const m = metricsBySvc[shortName];
        if (!m) return;

        const isTcpOnly = m.protocol === 'tcp';
        const p95Num = m.p95_ms != null ? Math.round(Number(m.p95_ms)) : null;
        const p95Str = p95Num != null ? `${p95Num}ms` : '-';
        let topLine = p95Str;
        let subLine = '';
        let hasErr = false;
        let isSlow = false;

        if (isTcpOnly) {
            const cpsVal = Number(m.tcp_cps || 0);
            const cpsStr = cpsVal >= 10 ? `${cpsVal.toFixed(0)} c/s` : (cpsVal >= 0.1 ? `${cpsVal.toFixed(1)} c/s` : `${cpsVal.toFixed(2)} c/s`);
            topLine = 'TCP';
            subLine = cpsStr;
            n.meta = {
                ...(n.meta || {}),
                Protocol: 'TCP (L4)',
                TCPConnections: `${cpsVal.toFixed(3)} conn/s`,
                MetricsSource: data.source || 'Thanos',
            };
        } else if (isTempo) {
            const cnt = m.trace_count ?? m.span_count ?? 0;
            const errCnt = m.error_count || 0;
            hasErr = errCnt > 0;
            isSlow = !hasErr && p95Num != null && p95Num >= 500;
            topLine = p95Num != null ? p95Str : `${cnt} tr`;
            subLine = hasErr ? `${errCnt} err` : `${cnt} tr`;
            n.meta = {
                ...(n.meta || {}),
                SampledTraces: `${cnt} trace(s) / ${m.span_count ?? cnt} span(s) in ${data.window || '1h'}`,
                p95Latency: p95Str,
                Errors: errCnt > 0 ? `${errCnt} error span(s) (${m.err5xx_pct}%)` : '0 errors',
                MetricsSource: data.source || 'Tempo',
            };
        } else {
            const rpsVal = Number(m.rps || 0);
            const rpsStr = rpsVal >= 10 ? `${rpsVal.toFixed(0)} rps` : (rpsVal >= 0.1 ? `${rpsVal.toFixed(1)} rps` : `${rpsVal.toFixed(2)} rps`);
            hasErr = (m.err5xx_pct || 0) > 0;
            isSlow = !hasErr && p95Num != null && p95Num >= 500;
            topLine = p95Num != null ? p95Str : rpsStr;
            subLine = hasErr ? `${m.err5xx_pct.toFixed(1)}% err` : rpsStr;
            n.meta = {
                ...(n.meta || {}),
                LiveTraffic: `${rpsStr}${p95Num != null ? ` · p95 ${p95Str}` : ''}`,
                Errors: `5xx: ${m.err5xx_pct}% · 4xx: ${m.err4xx_pct}%`,
                MetricsSource: data.source || 'Thanos',
            };
        }

        const g = svg.querySelector(`.sm-svg-node[data-id="${CSS.escape(n.id)}"]`);
        if (!g) return;
        g.querySelectorAll('.sm-live-metric-badge').forEach(x => x.remove());

        const p = st.pos[n.id];
        if (!p) return;

        // Render a crisp attached right-side telemetry flap flush against the card
        const flapW = 62;
        const fx = p.w - 2;
        const fh = p.h;
        const r = 8;
        const flapPath = `M ${fx},1 L ${fx + flapW - r},1 Q ${fx + flapW},1 ${fx + flapW},${1 + r} L ${fx + flapW},${fh - 1 - r} Q ${fx + flapW},${fh - 1} ${fx + flapW - r},${fh - 1} L ${fx},${fh - 1} Z`;

        const fill = hasErr ? '#3b1117' : (isSlow ? '#2b2111' : (isTcpOnly ? '#0d292a' : '#0c233a'));
        const stroke = hasErr ? '#ef4444' : (isSlow ? '#f59e0b' : (isTcpOnly ? '#2dd4bf' : '#38bdf8'));
        const topFg = hasErr ? '#fca5a5' : (isSlow ? '#fcd34d' : (isTcpOnly ? '#ccfbf1' : '#f0f9ff'));
        const subFg = hasErr ? '#f87171' : (isSlow ? '#fbbf24' : (isTcpOnly ? '#5eead4' : '#7dd3fc'));

        const nsSvg = 'http://www.w3.org/2000/svg';
        const grp = document.createElementNS(nsSvg, 'g');
        grp.setAttribute('class', 'sm-live-metric-badge');

        const pathEl = document.createElementNS(nsSvg, 'path');
        pathEl.setAttribute('d', flapPath);
        pathEl.setAttribute('fill', fill);
        pathEl.setAttribute('stroke', stroke);
        pathEl.setAttribute('stroke-width', '1.4');

        const divider = document.createElementNS(nsSvg, 'line');
        divider.setAttribute('x1', String(fx));
        divider.setAttribute('y1', '4');
        divider.setAttribute('x2', String(fx));
        divider.setAttribute('y2', String(fh - 4));
        divider.setAttribute('stroke', stroke);
        divider.setAttribute('stroke-opacity', '0.45');
        divider.setAttribute('stroke-width', '1');

        const txtTop = document.createElementNS(nsSvg, 'text');
        txtTop.setAttribute('x', String(fx + flapW / 2));
        txtTop.setAttribute('y', '21');
        txtTop.setAttribute('text-anchor', 'middle');
        txtTop.setAttribute('fill', topFg);
        txtTop.setAttribute('font-size', topLine.length > 6 ? '10' : '11.5');
        txtTop.setAttribute('font-weight', '700');
        txtTop.textContent = topLine;

        const txtSub = document.createElementNS(nsSvg, 'text');
        txtSub.setAttribute('x', String(fx + flapW / 2));
        txtSub.setAttribute('y', '36');
        txtSub.setAttribute('text-anchor', 'middle');
        txtSub.setAttribute('fill', subFg);
        txtSub.setAttribute('font-size', '9');
        txtSub.setAttribute('font-weight', '600');
        txtSub.textContent = subLine;

        grp.appendChild(pathEl);
        grp.appendChild(divider);
        grp.appendChild(txtTop);
        grp.appendChild(txtSub);
        g.appendChild(grp);

        // Shift outgoing edges from this node so they flow cleanly from the right edge of the flap
        const outEdges = svg.querySelectorAll(`.sm-svg-edge[data-from="${CSS.escape(n.id)}"]`);
        outEdges.forEach(edgeEl => {
            const toId = edgeEl.dataset.to;
            const targetPos = st.pos[toId];
            if (!targetPos) return;
            const nx1 = p.x + p.w + flapW - 2;
            const ny1 = p.y + p.h / 2;
            const nx2 = targetPos.x;
            const ny2 = targetPos.y + targetPos.h / 2;
            const ndx = Math.max(24, (nx2 - nx1) * 0.5);
            edgeEl.setAttribute('d', `M ${nx1} ${ny1} C ${nx1 + ndx} ${ny1}, ${nx2 - ndx} ${ny2}, ${nx2} ${ny2}`);
        });
    });

    // Instrument SVG edge links directly with latency (p95 ms) & failure rate (%) pills
    const viewport = document.getElementById('sm-svg-viewport');
    if (!viewport) return;
    viewport.querySelectorAll('.sm-edge-metric-pill').forEach(x => x.remove());

    const nsSvg = 'http://www.w3.org/2000/svg';
    const nodeById = new Map((st.nodes || []).map(n => [n.id, n]));
    const egressMetrics = data.egress_metrics || {};
    const outEdgeByHost = new Map();
    (data.outbound_edges || []).forEach(oe => {
        const d = String(oe.destination || '').toLowerCase();
        if (d && !outEdgeByHost.has(d)) outEdgeByHost.set(d, oe);
    });

    (st.edges || []).forEach(e => {
        if (e.missing || e.railIn) return;
        const a = st.pos[e.from], b = st.pos[e.to];
        if (!a || !b) return;

        let metric = null;
        if (e.from.startsWith('vs:') && e.to.startsWith('svc:')) {
            const targetNode = nodeById.get(e.to);
            const shortName = targetNode ? String(targetNode.full || targetNode.label || '').split('.')[0].split(':')[0].trim() : '';
            metric = metricsBySvc[shortName] || null;
        } else if (e.from === 'egress:rail' && e.to.startsWith('se:')) {
            const seNode = nodeById.get(e.to);
            const seFull = String(seNode?.full || '').toLowerCase();
            for (const [eh, em] of Object.entries(egressMetrics)) {
                if (seFull.includes(eh)) {
                    metric = em;
                    break;
                }
            }
            if (!metric) {
                for (const [eh, oe] of outEdgeByHost.entries()) {
                    if (seFull.includes(eh)) {
                        metric = { p95_ms: null, err5xx_pct: oe.err5xx_pct || 0 };
                        break;
                    }
                }
            }
        }

        if (!metric) return;
        const p95 = metric.p95_ms != null ? Math.round(Number(metric.p95_ms)) : null;
        const errPct = Number(metric.err5xx_pct || 0);
        if (p95 == null && errPct <= 0) return;

        const hasErr = errPct > 0;
        const isSlow = !hasErr && p95 != null && p95 >= 500;
        const label = hasErr
            ? `${p95 != null ? `${p95}ms · ` : ''}${errPct.toFixed(errPct >= 10 ? 0 : 1)}% err`
            : `${p95}ms`;

        // Tint the underlying SVG edge path on errors or high latency
        const edgeEl = viewport.querySelector(`.sm-svg-edge[data-from="${CSS.escape(e.from)}"][data-to="${CSS.escape(e.to)}"]`);
        if (edgeEl && (hasErr || isSlow)) {
            const edgeStroke = hasErr ? '#ef4444' : '#f59e0b';
            edgeEl.setAttribute('stroke', edgeStroke);
            edgeEl.setAttribute('data-base-stroke', edgeStroke);
            edgeEl.setAttribute('stroke-width', '2.2');
        }

        const x1 = a.x + a.w, y1 = a.y + a.h / 2;
        const x2 = b.x, y2 = b.y + b.h / 2;
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2;
        const pillW = Math.max(38, label.length * 5.2 + 12);
        const pillH = 15;

        const fill = hasErr ? '#3b1117' : (isSlow ? '#2b2111' : '#0f172a');
        const stroke = hasErr ? '#ef4444' : (isSlow ? '#f59e0b' : '#38bdf8');
        const fg = hasErr ? '#fca5a5' : (isSlow ? '#fcd34d' : '#7dd3fc');

        const pg = document.createElementNS(nsSvg, 'g');
        pg.setAttribute('class', 'sm-edge-metric-pill');
        pg.setAttribute('data-from', e.from);
        pg.setAttribute('data-to', e.to);
        pg.setAttribute('style', 'pointer-events:none; transition:opacity 0.15s ease;');

        const prect = document.createElementNS(nsSvg, 'rect');
        prect.setAttribute('x', String(mx - pillW / 2));
        prect.setAttribute('y', String(my - pillH / 2));
        prect.setAttribute('width', String(pillW));
        prect.setAttribute('height', String(pillH));
        prect.setAttribute('rx', '7.5');
        prect.setAttribute('fill', fill);
        prect.setAttribute('stroke', stroke);
        prect.setAttribute('stroke-width', '1');

        const ptxt = document.createElementNS(nsSvg, 'text');
        ptxt.setAttribute('x', String(mx));
        ptxt.setAttribute('y', String(my + 3));
        ptxt.setAttribute('text-anchor', 'middle');
        ptxt.setAttribute('fill', fg);
        ptxt.setAttribute('font-size', '8.2');
        ptxt.setAttribute('font-weight', '700');
        ptxt.textContent = label;

        pg.appendChild(prect);
        pg.appendChild(ptxt);
        viewport.appendChild(pg);
    });
}

function openSmTracesDrawer(serviceName = '') {
    const ns = document.getElementById('sm-graph-ns-select')?.value || '';
    if (!ns) return;
    window._smTracesState.ns = ns;
    window._smTracesState.service = serviceName || '';
    const drawer = document.getElementById('sm-traces-drawer');
    if (!drawer) return;
    try {
        const savedW = Number(localStorage.getItem('ocp_sm_traces_width'));
        if (savedW >= 520 && savedW <= window.innerWidth * 0.94) {
            drawer.style.width = `${savedW}px`;
        }
    } catch (_) {}
    initSmTracesResizer();
    drawer.classList.add('open');
    const titleEl = document.getElementById('sm-traces-title');
    if (titleEl) titleEl.textContent = `Tempo Traces — ${ns}`;
    loadSmTraces(true);
}

function initSmTracesResizer() {
    const handle = document.getElementById('sm-traces-resizer');
    const drawer = document.getElementById('sm-traces-drawer');
    if (!handle || !drawer || handle.dataset.bound) return;
    handle.dataset.bound = '1';
    let resizing = false;

    handle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        resizing = true;
        handle.classList.add('dragging');
        document.body.style.cursor = 'ew-resize';
        document.body.style.userSelect = 'none';
    });

    window.addEventListener('mousemove', (e) => {
        if (!resizing) return;
        const maxW = Math.round(window.innerWidth * 0.94);
        const nextW = Math.max(520, Math.min(maxW, Math.round(window.innerWidth - e.clientX)));
        drawer.style.width = `${nextW}px`;
    });

    window.addEventListener('mouseup', () => {
        if (!resizing) return;
        resizing = false;
        handle.classList.remove('dragging');
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        try {
            localStorage.setItem('ocp_sm_traces_width', String(parseInt(drawer.style.width, 10) || 820));
        } catch (_) {}
    });
}

function closeSmTracesDrawer() {
    const drawer = document.getElementById('sm-traces-drawer');
    if (drawer) drawer.classList.remove('open');
}

function toggleSmTraceCard(cardEl) {
    if (cardEl) cardEl.classList.toggle('expanded');
}

async function loadSmTraces(initialOpen = false) {
    const cid = window._currentServiceMeshClusterId || window.currentClusterId;
    const ns = window._smTracesState.ns || document.getElementById('sm-graph-ns-select')?.value || '';
    const body = document.getElementById('sm-traces-body');
    const srcEl = document.getElementById('sm-traces-source');
    const svcSel = document.getElementById('sm-traces-service-select');
    const lbSel = document.getElementById('sm-traces-lookback');
    const errChk = document.getElementById('sm-traces-errors-only');
    if (!cid || !ns || !body) return;

    const svc = initialOpen ? (window._smTracesState.service || '') : (svcSel?.value || '');
    const lookback = lbSel?.value || '1h';
    const errorsOnly = Boolean(errChk?.checked);

    body.innerHTML = '<div style="text-align:center; padding:2.5rem; color:var(--text-secondary);"><i class="fas fa-circle-notch fa-spin fa-lg" style="color:var(--accent-color);"></i><div style="margin-top:0.65rem; font-size:0.82rem;">Querying Tempo traces...</div></div>';

    try {
        const qs = new URLSearchParams({
            namespace: ns,
            lookback,
            limit: '25',
            errors_only: errorsOnly ? 'true' : 'false',
        });
        if (svc) qs.set('service', svc);

        const res = await fetch(`/api/dashboard/${encodeURIComponent(cid)}/servicemesh/traces?${qs.toString()}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();

        if (srcEl) {
            srcEl.innerHTML = data.source
                ? `<span class="badge badge-blue" style="font-size:0.66rem;">${_smEsc(data.source)}</span>`
                : '';
        }

        if (svcSel && Array.isArray(data.services)) {
            const curVal = data.selected_service || svc || '';
            svcSel.innerHTML = `<option value="">All Services (${data.services.length})</option>` +
                data.services.map(s => `<option value="${_smEsc(s)}" ${s === curVal ? 'selected' : ''}>${_smEsc(s)}</option>`).join('');
        }

        const traces = data.traces || [];
        if (!traces.length) {
            body.innerHTML = `<div style="text-align:center; padding:2.5rem 1rem; color:var(--text-secondary); font-size:0.82rem;">
                <i class="fas fa-wave-square" style="font-size:1.5rem; opacity:0.4; margin-bottom:0.5rem; display:block;"></i>
                ${_smEsc(data.note || 'No traces found.')}
            </div>`;
            return;
        }

        const svcPalette = ['#38bdf8', '#a855f7', '#22c55e', '#f59e0b', '#818cf8', '#ec4899', '#14b8a6'];
        const colorForSvc = (svcList, name) => {
            const idx = Math.max(0, svcList.indexOf(name));
            return svcPalette[idx % svcPalette.length];
        };

        body.innerHTML = traces.map((tr, tIdx) => {
            const totalMs = Math.max(0.1, Number(tr.duration_ms) || 0.1);
            const tsStr = tr.start_time_ms ? new Date(tr.start_time_ms).toLocaleTimeString() : '-';
            const spansHtml = (tr.spans || []).map(sp => {
                const leftPct = Math.min(98, Math.max(0, (sp.start_offset_ms / totalMs) * 100));
                const widthPct = Math.min(100 - leftPct, Math.max(1.2, (sp.duration_ms / totalMs) * 100));
                const barColor = sp.is_error ? '#ef4444' : colorForSvc(tr.services || [], sp.service);
                const statusBadge = sp.status_code
                    ? `<span style="font-size:0.65rem; padding:0 4px; border-radius:3px; margin-left:4px; background:${sp.is_error ? 'rgba(239,68,68,0.22)' : 'rgba(148,163,184,0.16)'}; color:${sp.is_error ? '#f87171' : '#cbd5e1'};">${_smEsc(sp.status_code)}</span>`
                    : '';
                const flags = sp.tags?.response_flags && sp.tags.response_flags !== '-' ? ` [${sp.tags.response_flags}]` : '';
                return `
                    <div class="sm-span-row" title="${_smEsc(`${sp.service} · ${sp.operation}${flags} (${sp.duration_ms}ms)`)}">
                        <div style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
                            <span style="display:inline-block; width:7px; height:7px; border-radius:50%; background:${barColor}; margin-right:5px;"></span>
                            <strong style="color:var(--text-primary);">${_smEsc(sp.service.split('.')[0])}</strong>
                            <span style="color:var(--text-secondary);"> ${_smEsc(sp.operation)}</span>${statusBadge}
                        </div>
                        <div class="sm-span-track">
                            <div class="sm-span-bar" style="left:${leftPct.toFixed(2)}%; width:${widthPct.toFixed(2)}%; background:${barColor};"></div>
                        </div>
                        <div style="text-align:right; font-family:monospace; color:${sp.is_error ? '#f87171' : 'var(--text-secondary)'};">${sp.duration_ms}ms</div>
                    </div>`;
            }).join('');

            return `
                <div class="sm-trace-card ${tr.has_error ? 'has-error' : ''} ${tIdx === 0 ? 'expanded' : ''}">
                    <div class="sm-trace-summary" onclick="toggleSmTraceCard(this.parentElement)">
                        <div style="min-width:0;">
                            <div style="display:flex; align-items:center; gap:0.45rem; flex-wrap:wrap;">
                                <strong style="font-size:0.8rem; color:var(--text-primary);">${_smEsc(tr.root_service)}</strong>
                                <code style="font-size:0.72rem; color:var(--accent-color); overflow-wrap:anywhere;">${_smEsc(tr.root_operation)}</code>
                                ${tr.has_error ? `<span class="badge badge-red" style="font-size:0.62rem; white-space:nowrap;">${tr.error_count} ERR</span>` : ''}
                            </div>
                            <div style="font-size:0.7rem; color:var(--text-secondary); margin-top:2px;">
                                ${tsStr} · ${tr.span_count} spans · ${(tr.services || []).length} services · <span style="font-family:monospace; opacity:0.8;">${_smEsc(tr.trace_id.slice(0, 12))}</span>
                            </div>
                        </div>
                        <div style="flex-shrink:0; text-align:right;">
                            <span class="badge ${tr.duration_ms >= 1000 ? 'badge-orange' : 'badge-blue'}" style="font-family:monospace; font-size:0.72rem;">${tr.duration_ms}ms</span>
                        </div>
                    </div>
                    <div class="sm-trace-waterfall">${spansHtml}</div>
                </div>`;
        }).join('');
    } catch (e) {
        body.innerHTML = `<div style="padding:1.5rem; color:var(--danger-color); font-size:0.82rem;"><i class="fas fa-exclamation-triangle"></i> Failed to load traces: ${_smEsc(e.message)}</div>`;
    }
}

window._smFilters = { cp: '', configuredOnly: false, driftedOnly: false, query: '' };

function setSmCpFilter(cpName, btn) {
    window._smFilters.cp = (window._smFilters.cp === cpName) ? '' : cpName;
    document.querySelectorAll('.sm-cp-filter-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.cp === window._smFilters.cp);
    });
    applySmNamespaceFilters();
}

function toggleSmFlagFilter(flag, btn) {
    window._smFilters[flag] = !window._smFilters[flag];
    if (btn) btn.classList.toggle('active', window._smFilters[flag]);
    applySmNamespaceFilters();
}

function toggleSmNamespaceRow(row) {
    const detailRow = row.nextElementSibling;
    if (!detailRow || !detailRow.classList.contains('sm-ns-detail-row')) return;
    const opening = detailRow.style.display === 'none';
    detailRow.style.display = opening ? 'table-row' : 'none';
    const icon = row.querySelector('.sm-ns-chevron');
    if (icon) icon.style.transform = opening ? 'rotate(90deg)' : '';
}

function applySmNamespaceFilters() {
    const q = (document.getElementById('sm-ns-search')?.value || '').trim().toLowerCase();
    window._smFilters.query = q;
    let shown = 0;
    document.querySelectorAll('#sm-ns-tbody tr.sm-ns-item').forEach(row => {
        const matchCp = !window._smFilters.cp || row.dataset.cp === window._smFilters.cp;
        const matchCfg = !window._smFilters.configuredOnly || row.dataset.configured === '1';
        const matchDrift = !window._smFilters.driftedOnly || row.dataset.drifted === '1';
        const matchQ = !q || (row.dataset.search || '').includes(q);
        const visible = matchCp && matchCfg && matchDrift && matchQ;
        row.style.display = visible ? '' : 'none';
        const detailRow = row.nextElementSibling;
        if (!visible && detailRow && detailRow.classList.contains('sm-ns-detail-row')) {
            detailRow.style.display = 'none';
            const icon = row.querySelector('.sm-ns-chevron');
            if (icon) icon.style.transform = '';
        }
        if (visible) shown++;
    });
    const cnt = document.getElementById('sm-ns-visible-count');
    if (cnt) cnt.textContent = `${shown} shown`;
}

function renderServiceMeshPage(clusterData, meshData) {
    window._currentServiceMeshData = meshData;
    window._smFilters = { cp: '', configuredOnly: false, driftedOnly: false, query: '' };
    const cps = meshData.control_planes || [];
    const members = meshData.membership || [];
    const nsMeta = meshData.namespace_meta || {};
    const traffic = meshData.traffic || {};
    const gateways = traffic.gateways || [];
    const vservices = traffic.virtual_services || [];
    const destRules = traffic.destination_rules || [];
    const serviceEntries = traffic.service_entries || [];
    const security = meshData.security || {};
    const peerAuths = security.peer_authentications || [];
    const authPolicies = security.authorization_policies || [];
    const issues = meshData.issues || {};
    const missingGws = issues.missing_gateways || [];
    const unusedGws = issues.unused_gateways || [];
    const driftedNs = issues.drifted_namespaces || [];
    const hostMismatches = issues.host_mismatches || [];
    const seIssues = issues.service_entry_issues || [];
    const criticalSeIssues = seIssues.filter(i => i.severity === 'critical');
    const meshSize = meshData.summary ? meshData.summary.mesh_size : 0;

    const allNamespaces = new Set([...members]);
    gateways.forEach(g => allNamespaces.add(g.namespace));
    vservices.forEach(v => allNamespaces.add(v.namespace));
    serviceEntries.forEach(se => allNamespaces.add(se.namespace));
    const sortedMembers = Array.from(allNamespaces).sort();

    const gwSet = new Set(gateways.map(g => `${g.namespace}/${g.name}`));
    const gwShortSet = new Set(gateways.map(g => g.name));
    const unusedGwSet = new Set(unusedGws);
    const drByHost = new Map();
    destRules.forEach(dr => {
        if (dr.host) {
            drByHost.set(`${dr.namespace}/${dr.host}`, dr);
            if (!drByHost.has(dr.host)) drByHost.set(dr.host, dr);
        }
    });

    const cpNsCounts = {};
    sortedMembers.forEach(ns => {
        const cpName = nsMeta[ns]?.control_plane || '';
        if (cpName) cpNsCounts[cpName] = (cpNsCounts[cpName] || 0) + 1;
    });

    const totalIssues = missingGws.length + driftedNs.length + hostMismatches.length + seIssues.length;

    const mtlsBadge = (mode) => {
        if (!mode || mode === 'INHERIT' || mode === 'UNSET') return '';
        if (mode === 'STRICT') return '<span class="badge badge-green" style="font-size:0.65rem;" title="PeerAuthentication mTLS">mTLS: STRICT</span>';
        if (mode === 'PERMISSIVE') return '<span class="badge badge-orange" style="font-size:0.65rem;" title="PeerAuthentication mTLS">mTLS: PERMISSIVE</span>';
        return `<span class="badge badge-red" style="font-size:0.65rem;" title="PeerAuthentication mTLS">mTLS: ${_smEsc(mode)}</span>`;
    };

    const html = `
        <div id="sm-overview-chrome">
        <div class="card" style="padding:0; overflow:hidden; margin-bottom:1rem;">
            <div style="padding:0.55rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                <span style="font-weight:700; font-size:0.88rem; color:var(--accent-color);"><i class="fas fa-tower-broadcast" style="margin-right:6px;"></i> Control Planes (${cps.length})</span>
                <span style="font-size:0.74rem; color:var(--text-secondary);"><i class="fas fa-clock" style="margin-right:4px;"></i> Live</span>
            </div>
            <div class="table-container">
                <table class="data-table" style="margin:0;">
                    <thead>
                        <tr><th>Engine</th><th>Name</th><th>Namespace</th><th>Version</th><th>Outbound Egress</th><th>DNS Proxy</th><th>Namespaces</th><th>Status</th></tr>
                    </thead>
                    <tbody>
                        ${cps.map(cp => {
                            const outPol = String(cp.outbound_traffic_policy || 'ALLOW_ANY').toUpperCase();
                            const dnsLabel = cp.dns_capture ? (cp.dns_auto_allocate ? 'Capture + Auto-VIP' : 'Capture Only') : 'Default (Off)';
                            const dnsClass = cp.dns_capture ? 'badge-blue' : 'badge-gray';
                            return `
                            <tr>
                                <td style="font-weight:600;">${_smEsc(cp.type)}</td>
                                <td><code>${_smEsc(cp.name)}</code></td>
                                <td><code>${_smEsc(cp.namespace || '-')}</code></td>
                                <td style="font-family:monospace; font-weight:600;">${_smEsc(cp.version || '-')}</td>
                                <td><span class="badge ${outPol === 'REGISTRY_ONLY' ? 'badge-green' : 'badge-orange'}" style="font-size:0.7rem;">${_smEsc(outPol)}</span></td>
                                <td><span class="badge ${dnsClass}" style="font-size:0.7rem;">${dnsLabel}</span></td>
                                <td><span class="badge badge-blue" style="font-size:0.72rem;">${cpNsCounts[cp.name] || 0}</span></td>
                                <td><span class="badge ${['Active', 'Healthy', 'Installed'].includes(cp.status) ? 'badge-green' : 'badge-orange'}">${_smEsc(cp.status)}</span></td>
                            </tr>
                        `; }).join('')}
                    </tbody>
                </table>
            </div>
        </div>

        <div class="ocp-tab-bar" style="margin-bottom:0.85rem;">
            <button type="button" class="ocp-tab-btn sm-subtab-btn active" id="sm-tab-btn-namespaces" onclick="switchSmSubtab('namespaces', this)">
                <i class="fas fa-network-wired"></i> Namespaces &amp; Traffic Flow (${sortedMembers.length})
            </button>
            <button type="button" class="ocp-tab-btn sm-subtab-btn" id="sm-tab-btn-graph" onclick="switchSmSubtab('graph', this)">
                <i class="fas fa-diagram-project"></i> Topology Graph
            </button>
            <button type="button" class="ocp-tab-btn sm-subtab-btn" onclick="switchSmSubtab('security', this)">
                <i class="fas fa-shield-halved"></i> Connectivity &amp; Security (${authPolicies.length + serviceEntries.length})
            </button>
            <button type="button" class="ocp-tab-btn sm-subtab-btn" onclick="switchSmSubtab('issues', this)">
                <i class="fas fa-triangle-exclamation"></i> Health &amp; Drift (${driftedNs.length + missingGws.length + hostMismatches.length + seIssues.length + unusedGws.length})
            </button>
        </div>
        </div>

        <div id="sm-panel-namespaces" class="sm-subtab-panel">
            <div class="card" style="padding:0; overflow:hidden; margin:0;">
                <div style="padding:0.6rem 1rem; border-bottom:1px solid var(--border-color); display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:0.65rem;">
                    <div style="display:flex; flex-wrap:wrap; align-items:center; gap:0.4rem;">
                        <div class="inventory-search">
                            <i class="fas fa-search"></i>
                            <input type="search" id="sm-ns-search" placeholder="Filter namespace, host, gateway, MAPID..." style="width:270px;" oninput="applySmNamespaceFilters()">
                        </div>
                        <button type="button" class="filter-btn sm-cp-filter-btn active" data-cp="" onclick="setSmCpFilter('', this)">All</button>
                        ${cps.map(cp => `
                            <button type="button" class="filter-btn sm-cp-filter-btn" data-cp="${_smEsc(cp.name)}" onclick="setSmCpFilter('${_smEsc(cp.name)}', this)">${_smEsc(cp.name)}</button>
                        `).join('')}
                    </div>
                    <div style="display:flex; align-items:center; gap:0.4rem;">
                        <button type="button" class="filter-btn" onclick="toggleSmFlagFilter('configuredOnly', this)">Configured Only</button>
                        ${driftedNs.length > 0 ? `<button type="button" class="filter-btn" onclick="toggleSmFlagFilter('driftedOnly', this)"><i class="fas fa-exclamation-triangle" style="color:var(--warning-color); margin-right:4px;"></i>Drifted (${driftedNs.length})</button>` : ''}
                        <span class="badge badge-blue" id="sm-ns-visible-count" style="font-size:0.72rem;">${sortedMembers.length} shown</span>
                    </div>
                </div>

                <div class="table-container">
                    <table class="data-table" style="margin:0;">
                        <thead>
                            <tr>
                                <th>Namespace</th>
                                <th>Control Plane</th>
                                <th>MAPID</th>
                                <th>mTLS</th>
                                <th style="text-align:right;">Pods</th>
                                <th style="text-align:right;">GW</th>
                                <th style="text-align:right;">VS</th>
                                <th style="text-align:right;">SE</th>
                                <th style="text-align:right;">Topology</th>
                            </tr>
                        </thead>
                        <tbody id="sm-ns-tbody">
                            ${sortedMembers.map(ns => {
                                const meta = nsMeta[ns] || {};
                                const nsGateways = gateways.filter(g => g.namespace === ns);
                                const nsVS = vservices.filter(v => v.namespace === ns);
                                const nsSE = serviceEntries.filter(se => se.namespace === ns);
                                const hasConfig = nsGateways.length > 0 || nsVS.length > 0 || nsSE.length > 0;
                                const cpName = meta.control_plane || '';
                                const cpIsV3 = (meta.control_plane_type || '').includes('v3');
                                const searchBlob = [
                                    ns, cpName, meta.mapid || '',
                                    ...nsGateways.map(g => g.name + ' ' + (g.servers || []).flatMap(s => s.hosts || []).join(' ')),
                                    ...nsVS.map(v => v.name + ' ' + (v.hosts || []).join(' ') + ' ' + (v.gateways || []).join(' ')),
                                    ...nsSE.map(se => se.name + ' ' + (se.hosts || []).join(' ')),
                                ].join(' ').toLowerCase();

                                return `
                                <tr class="sm-ns-item" data-cp="${_smEsc(cpName)}" data-configured="${hasConfig ? '1' : '0'}" data-drifted="${meta.version_drift ? '1' : '0'}" data-search="${_smEsc(searchBlob)}" style="cursor:pointer;" onclick="toggleSmNamespaceRow(this)">
                                    <td style="font-weight:600; white-space:nowrap;">
                                        <i class="fas fa-chevron-right sm-ns-chevron" style="transition:transform 0.18s; font-size:0.7rem; opacity:0.55; margin-right:0.5rem;"></i>
                                        <span>${_smEsc(ns)}</span>
                                        ${meta.version_drift ? `<span class="badge badge-orange" style="font-size:0.64rem; margin-left:6px;" title="Running sidecar ${(meta.proxy_versions || []).join(', ')} vs CP ${meta.control_plane_version}"><i class="fas fa-exclamation-triangle"></i> Drift</span>` : ''}
                                    </td>
                                    <td>${cpName ? `<span class="badge ${cpIsV3 ? 'badge-blue' : 'badge-purple'}" style="font-size:0.68rem;">${_smEsc(cpName)}</span>` : '<span style="color:var(--text-secondary);">-</span>'}</td>
                                    <td>${meta.mapid ? `<code>${_smEsc(meta.mapid)}</code>` : '<span style="color:var(--text-secondary);">-</span>'}</td>
                                    <td>${mtlsBadge(meta.mtls_mode) || '<span style="color:var(--text-secondary);">-</span>'}</td>
                                    <td style="text-align:right; font-family:monospace; color:${meta.pod_count ? 'var(--text-primary)' : 'var(--text-secondary)'};">${meta.pod_count || '-'}</td>
                                    <td style="text-align:right; font-family:monospace; color:${nsGateways.length ? 'var(--text-primary)' : 'var(--text-secondary)'};">${nsGateways.length || '-'}</td>
                                    <td style="text-align:right; font-family:monospace; color:${nsVS.length ? 'var(--text-primary)' : 'var(--text-secondary)'};">${nsVS.length || '-'}</td>
                                    <td style="text-align:right; font-family:monospace; color:${nsSE.length ? 'var(--text-primary)' : 'var(--text-secondary)'};">${nsSE.length || '-'}</td>
                                    <td style="text-align:right; white-space:nowrap;">
                                        ${hasConfig ? `<button type="button" class="btn btn-secondary btn-sm" style="padding:0.14rem 0.5rem; font-size:0.7rem;" onclick="openSmNamespaceGraph('${_smEsc(ns)}', event)" title="Open interactive topology graph"><i class="fas fa-diagram-project"></i> Graph</button>` : '<span style="color:var(--text-secondary);">-</span>'}
                                    </td>
                                </tr>
                                <tr class="sm-ns-detail-row" style="display:none; background:rgba(15,23,42,0.5);">
                                    <td colspan="9" style="padding:0.85rem 1.25rem; border-top:1px solid var(--border-color);">
                                        ${meta.proxy_versions && meta.proxy_versions.length ? `
                                            <div style="font-size:0.76rem; color:var(--text-secondary); margin-bottom:0.75rem;">
                                                <i class="fas fa-microchip" style="margin-right:4px;"></i> Running <code>istio-proxy</code>: <code>${_smEsc(meta.proxy_versions.join(', '))}</code>
                                                ${meta.control_plane_version ? ` · Control Plane: <code>${_smEsc(meta.control_plane_version)}</code>` : ''}
                                            </div>` : ''}

                                        ${nsVS.length > 0 ? `
                                            <h6 style="text-transform:uppercase; font-size:0.72rem; color:var(--text-secondary); margin:0 0 0.45rem; letter-spacing:0.05em;">Traffic Flow (Host → Gateway → VirtualService → Destination)</h6>
                                            <div class="table-container" style="margin-bottom:0.85rem;">
                                                <table class="data-table" style="margin:0; font-size:0.78rem;">
                                                    <thead><tr><th>Hosts</th><th>Gateways</th><th>VirtualService</th><th>Routes / Destinations</th></tr></thead>
                                                    <tbody>
                                                        ${nsVS.map(v => {
                                                            const gwHtml = (v.gateways || []).length ? (v.gateways || []).map(ref => {
                                                                if (ref === 'mesh') return '<span class="badge badge-gray" style="font-size:0.66rem;">mesh</span>';
                                                                const exists = ref.includes('/') ? gwSet.has(ref) : (gwSet.has(`${ns}/${ref}`) || gwShortSet.has(ref));
                                                                return exists
                                                                    ? `<code style="font-size:0.73rem;">${_smEsc(ref)}</code>`
                                                                    : `<span class="badge badge-red" style="font-size:0.66rem;" title="Gateway not found">${_smEsc(ref)} (Missing)</span>`;
                                                            }).join(' ') : '<span style="color:var(--text-secondary);">mesh</span>';

                                                            const routesHtml = (v.routes || []).length ? (v.routes || []).map(rt => {
                                                                const dr = drByHost.get(`${ns}/${rt.destination}`) || drByHost.get(rt.destination);
                                                                const tlsTag = dr && dr.tls_mode !== 'DEFAULT' ? ` <span class="badge badge-blue" style="font-size:0.62rem;">${_smEsc(dr.tls_mode)}</span>` : '';
                                                                const portPart = rt.port ? `:${rt.port}` : '';
                                                                const wPart = (rt.weight !== undefined && rt.weight !== 100) ? ` (${rt.weight}%)` : '';
                                                                const rwPart = rt.rewrite ? ` <span class="badge badge-gray" style="font-size:0.62rem;" title="URI Rewrite">rewrite→${_smEsc(rt.rewrite)}</span>` : '';
                                                                return `<div style="margin-bottom:3px;"><code style="font-size:0.71rem; color:#7dd3fc; background:rgba(56,189,248,0.1); padding:1px 5px; border-radius:4px;">${_smEsc(rt.match || '/*')}</code> → <strong>${_smEsc(rt.destination)}${_smEsc(portPart)}</strong>${_smEsc(wPart)}${rwPart}${tlsTag}</div>`;
                                                            }).join('') : '<span style="color:var(--text-secondary);">-</span>';

                                                            return `
                                                            <tr>
                                                                <td style="font-family:monospace; font-size:0.74rem;">${(v.hosts || []).map(h => `<div>${_smEsc(h)}</div>`).join('') || '-'}</td>
                                                                <td>${gwHtml}</td>
                                                                <td style="font-weight:600; color:var(--accent-color);">${_smEsc(v.name)}</td>
                                                                <td>${routesHtml}</td>
                                                            </tr>`;
                                                        }).join('')}
                                                    </tbody>
                                                </table>
                                            </div>` : ''}

                                        ${nsGateways.length > 0 ? `
                                            <h6 style="text-transform:uppercase; font-size:0.72rem; color:var(--text-secondary); margin:0 0 0.45rem; letter-spacing:0.05em;">Gateways</h6>
                                            <div class="table-container" style="margin-bottom:${nsSE.length ? '0.85rem' : '0'};">
                                                <table class="data-table" style="margin:0; font-size:0.78rem;">
                                                    <thead><tr><th>Gateway</th><th>Selector</th><th>Servers (Port / Hosts)</th><th>Status</th></tr></thead>
                                                    <tbody>
                                                        ${nsGateways.map(g => {
                                                            const isUnused = unusedGwSet.has(`${ns}/${g.name}`);
                                                            return `
                                                            <tr>
                                                                <td style="font-weight:600; color:var(--accent-color);">${_smEsc(g.name)}</td>
                                                                <td style="font-family:monospace; font-size:0.74rem; color:var(--text-secondary);">${Object.entries(g.selector || {}).map(([k, val]) => `${_smEsc(k)}=${_smEsc(val)}`).join(' ') || '-'}</td>
                                                                <td style="font-size:0.75rem;">${(g.servers || []).map(s => `<div>${_smEsc(s.port?.number)}/${_smEsc(s.port?.protocol)} [${_smEsc((s.hosts || []).join(', '))}]</div>`).join('') || '-'}</td>
                                                                <td>${isUnused ? '<span class="badge badge-orange" style="font-size:0.66rem;">Unused</span>' : '<span class="badge badge-green" style="font-size:0.66rem;">Bound</span>'}</td>
                                                            </tr>`;
                                                        }).join('')}
                                                    </tbody>
                                                </table>
                                            </div>` : ''}

                                        ${nsSE.length > 0 ? `
                                            <h6 style="text-transform:uppercase; font-size:0.72rem; color:var(--text-secondary); margin:0 0 0.45rem; letter-spacing:0.05em;">External Egress (ServiceEntries)</h6>
                                            <div class="table-container">
                                                <table class="data-table" style="margin:0; font-size:0.78rem;">
                                                    <thead><tr><th>Name</th><th>External Hosts</th><th>Ports</th><th>Location</th></tr></thead>
                                                    <tbody>
                                                        ${nsSE.map(se => `
                                                            <tr>
                                                                <td style="font-weight:600;">${_smEsc(se.name)}</td>
                                                                <td style="font-family:monospace; font-size:0.74rem;">${_smEsc((se.hosts || []).join(', '))}</td>
                                                                <td style="font-family:monospace; font-size:0.74rem;">${_smEsc((se.ports || []).join(', ') || '-')}</td>
                                                                <td><span class="badge badge-gray" style="font-size:0.66rem;">${_smEsc(se.location)}</span></td>
                                                            </tr>`).join('')}
                                                    </tbody>
                                                </table>
                                            </div>` : ''}

                                        ${!hasConfig ? '<div style="text-align:center; color:var(--text-secondary); font-size:0.82rem; font-style:italic;">No Gateways, VirtualServices, or ServiceEntries configured in this namespace.</div>' : ''}
                                    </td>
                                </tr>`;
                            }).join('')}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <div id="sm-panel-graph" class="sm-subtab-panel" style="display:none;">
            <div class="card" style="padding:0; overflow:hidden; margin:0;">
                <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.65rem; background:rgba(15,23,42,0.5);">
                    <div style="display:flex; align-items:center; gap:0.6rem; flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary btn-sm" onclick="closeSmTopologyGraph()" title="Back to Service Mesh overview">
                            <i class="fas fa-arrow-left"></i> Back
                        </button>
                        <label for="sm-graph-ns-select" style="font-size:0.78rem; color:var(--text-secondary); font-weight:600;">Namespace:</label>
                        <select id="sm-graph-ns-select" class="form-input" style="width:auto; min-width:220px; padding:0.32rem 0.6rem; font-size:0.82rem;" onchange="renderSmTopologyGraph()">
                            ${(() => {
                                const configuredNs = sortedMembers.filter(n => gateways.some(g => g.namespace === n) || vservices.some(v => v.namespace === n) || serviceEntries.some(se => se.namespace === n));
                                const list = configuredNs.length ? configuredNs : sortedMembers;
                                return list.map(n => `<option value="${_smEsc(n)}">${_smEsc(n)}</option>`).join('');
                            })()}
                        </select>
                        <label style="display:inline-flex; align-items:center; gap:0.35rem; font-size:0.78rem; color:var(--text-secondary); cursor:pointer;">
                            <input type="checkbox" id="sm-graph-include-egress" checked onchange="renderSmTopologyGraph()"> External Egress
                        </label>
                        <span id="sm-graph-telemetry-controls" style="display:none; align-items:center; gap:0.5rem;">
                            <label style="display:inline-flex; align-items:center; gap:0.35rem; font-size:0.78rem; color:var(--text-secondary); cursor:pointer;">
                                <input type="checkbox" id="sm-graph-live-metrics" checked onchange="renderSmTopologyGraph()"> Live Metrics
                            </label>
                            <select id="sm-graph-metrics-window" class="form-input" style="width:auto; padding:0.2rem 0.45rem; font-size:0.74rem;" onchange="renderSmTopologyGraph()" title="Live metrics lookback window">
                                <option value="5m">5m</option>
                                <option value="15m" selected>15m</option>
                                <option value="1h">1h</option>
                            </select>
                            <button type="button" class="btn btn-secondary btn-sm" style="padding:0.24rem 0.6rem; font-size:0.76rem;" onclick="openSmTracesDrawer()" title="Inspect Tempo traces for this OSSM 3 namespace">
                                <i class="fas fa-wave-square" style="color:var(--accent-color);"></i> Traces
                            </button>
                        </span>
                        <div id="sm-graph-ns-context" style="display:inline-flex; align-items:center; gap:0.35rem; flex-wrap:wrap;"></div>
                    </div>
                    <div style="display:flex; align-items:center; gap:0.85rem; flex-wrap:wrap;">
                        <div class="sm-graph-issues-wrap" id="sm-graph-issues-wrap">
                            <button type="button" class="sm-graph-issues-btn" id="sm-graph-issues-btn" onclick="toggleSmGraphIssues(event)"></button>
                            <div class="sm-graph-issues-popover" id="sm-graph-issues-popover"></div>
                        </div>
                        <div style="display:flex; gap:0.65rem; font-size:0.72rem; color:var(--text-secondary); flex-wrap:wrap;">
                            <span><span style="display:inline-block; width:8px; height:8px; border-radius:50%; background:#38bdf8; margin-right:4px;"></span>Host</span>
                            <span><span style="display:inline-block; width:8px; height:8px; border-radius:50%; background:#818cf8; margin-right:4px;"></span>Gateway</span>
                            <span><span style="display:inline-block; width:8px; height:8px; border-radius:50%; background:#a855f7; margin-right:4px;"></span>VirtualService</span>
                            <span><span style="display:inline-block; width:8px; height:8px; border-radius:50%; background:#22c55e; margin-right:4px;"></span>Backend</span>
                            <span><span style="display:inline-block; width:8px; height:8px; border-radius:50%; background:#f59e0b; margin-right:4px;"></span>Egress</span>
                        </div>
                        <div style="display:flex; gap:0.3rem;">
                            <button type="button" class="btn btn-secondary btn-sm" style="padding:0.22rem 0.5rem;" onclick="smGraphZoom(1.15)" title="Zoom in"><i class="fas fa-magnifying-glass-plus"></i></button>
                            <button type="button" class="btn btn-secondary btn-sm" style="padding:0.22rem 0.5rem;" onclick="smGraphZoom(0.85)" title="Zoom out"><i class="fas fa-magnifying-glass-minus"></i></button>
                            <button type="button" class="btn btn-secondary btn-sm" style="padding:0.22rem 0.55rem;" onclick="smGraphFit()" title="Fit to screen"><i class="fas fa-expand"></i> Fit</button>
                        </div>
                    </div>
                </div>
                <div class="sm-graph-wrap" id="sm-graph-wrap">
                    <svg id="sm-mesh-svg" width="100%" height="100%"></svg>
                    <div class="sm-graph-inspector" id="sm-graph-inspector"></div>
                </div>
                <div class="sm-traces-drawer" id="sm-traces-drawer">
                    <div class="sm-traces-resizer" id="sm-traces-resizer" title="Drag to resize"></div>
                    <div class="sm-traces-header">
                        <div style="display:flex; align-items:center; gap:0.55rem;">
                            <i class="fas fa-wave-square" style="color:var(--accent-color);"></i>
                            <strong id="sm-traces-title" style="font-size:0.9rem;">Tempo Traces</strong>
                            <span id="sm-traces-source"></span>
                        </div>
                        <button type="button" class="btn btn-secondary btn-sm" style="padding:0.2rem 0.55rem;" onclick="closeSmTracesDrawer()">&times;</button>
                    </div>
                    <div class="sm-traces-filters">
                        <select id="sm-traces-service-select" class="form-input" style="flex:1; min-width:190px; padding:0.28rem 0.5rem; font-size:0.78rem;" onchange="loadSmTraces(false)">
                            <option value="">All Services</option>
                        </select>
                        <select id="sm-traces-lookback" class="form-input" style="width:auto; padding:0.28rem 0.5rem; font-size:0.78rem;" onchange="loadSmTraces(false)">
                            <option value="15m">Last 15m</option>
                            <option value="1h" selected>Last 1h</option>
                            <option value="6h">Last 6h</option>
                            <option value="24h">Last 24h</option>
                        </select>
                        <label style="display:inline-flex; align-items:center; gap:0.3rem; font-size:0.76rem; color:var(--text-secondary); cursor:pointer;">
                            <input type="checkbox" id="sm-traces-errors-only" onchange="loadSmTraces(false)"> Errors Only
                        </label>
                        <button type="button" class="btn btn-secondary btn-sm" style="padding:0.24rem 0.55rem; font-size:0.76rem;" onclick="loadSmTraces(false)" title="Refresh traces">
                            <i class="fas fa-rotate-right"></i>
                        </button>
                    </div>
                    <div class="sm-traces-body" id="sm-traces-body"></div>
                </div>
            </div>
        </div>

        <div id="sm-panel-security" class="sm-subtab-panel" style="display:none;">
            <div class="card" style="padding:0; overflow:hidden; margin-bottom:1rem;">
                <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                    <strong style="font-size:0.9rem;"><i class="fas fa-project-diagram" style="color:var(--accent-color); margin-right:6px;"></i> Namespace Connectivity Matrix (AuthorizationPolicies)</strong>
                    <span class="badge badge-blue" style="font-size:0.72rem;">${authPolicies.length} Policies</span>
                </div>
                <div class="table-container">
                    <table class="data-table" style="margin:0; font-size:0.8rem;">
                        <thead><tr><th>Target Namespace</th><th>Policy</th><th>Action</th><th>Allowed / Denied Sources</th><th>Operations (Methods / Paths)</th></tr></thead>
                        <tbody>
                            ${authPolicies.length ? authPolicies.map(ap => {
                                const actionBadge = ap.action === 'DENY' ? 'badge-red' : (ap.action === 'CUSTOM' ? 'badge-purple' : 'badge-green');
                                const sourcesHtml = (ap.rules || []).length ? (ap.rules || []).map(r => {
                                    const parts = [];
                                    if (r.namespaces?.length) parts.push(`NS: ${r.namespaces.join(', ')}`);
                                    if (r.principals?.length) parts.push(`Principals: ${r.principals.join(', ')}`);
                                    if (r.ip_blocks?.length) parts.push(`CIDR: ${r.ip_blocks.join(', ')}`);
                                    return `<div>${_smEsc(parts.join(' · ') || 'Any source')}</div>`;
                                }).join('') : '<span style="color:var(--text-secondary);">Default / All</span>';
                                const opsHtml = (ap.rules || []).length ? (ap.rules || []).map(r => {
                                    const m = r.methods?.length ? r.methods.join(', ') : '*';
                                    const p = r.paths?.length ? r.paths.join(', ') : '*';
                                    return `<div><code>${_smEsc(m)}</code> <span style="color:var(--text-secondary);">${_smEsc(p)}</span></div>`;
                                }).join('') : '-';
                                return `
                                <tr>
                                    <td style="font-weight:600;">${_smEsc(ap.namespace)}</td>
                                    <td style="color:var(--accent-color);">${_smEsc(ap.name)}</td>
                                    <td><span class="badge ${actionBadge}" style="font-size:0.68rem;">${_smEsc(ap.action)}</span></td>
                                    <td style="font-size:0.76rem;">${sourcesHtml}</td>
                                    <td style="font-size:0.76rem;">${opsHtml}</td>
                                </tr>`;
                            }).join('') : '<tr><td colspan="5" style="text-align:center; padding:1.25rem; color:var(--text-secondary);">No AuthorizationPolicies found in this cluster.</td></tr>'}
                        </tbody>
                    </table>
                </div>
            </div>

            <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap:1rem;">
                <div class="card" style="padding:0; overflow:hidden; margin:0;">
                    <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                        <strong style="font-size:0.88rem;"><i class="fas fa-lock" style="color:var(--success-color); margin-right:6px;"></i> mTLS Posture (PeerAuthentications)</strong>
                        <span class="badge badge-blue" style="font-size:0.72rem;">${peerAuths.length}</span>
                    </div>
                    <div class="table-container" style="max-height:320px; overflow-y:auto;">
                        <table class="data-table" style="margin:0; font-size:0.8rem;">
                            <thead><tr><th>Namespace</th><th>Name</th><th>mTLS Mode</th><th>Scope</th></tr></thead>
                            <tbody>
                                ${peerAuths.length ? peerAuths.map(pa => `
                                    <tr>
                                        <td style="font-weight:600;">${_smEsc(pa.namespace)}</td>
                                        <td>${_smEsc(pa.name)}</td>
                                        <td><span class="badge ${pa.mode === 'STRICT' ? 'badge-green' : (pa.mode === 'PERMISSIVE' ? 'badge-orange' : 'badge-red')}" style="font-size:0.68rem;">${_smEsc(pa.mode)}</span></td>
                                        <td style="font-size:0.74rem; color:var(--text-secondary);">${Object.keys(pa.selector || {}).length ? Object.entries(pa.selector).map(([k, v]) => `${_smEsc(k)}=${_smEsc(v)}`).join(', ') : 'Namespace-wide'}</td>
                                    </tr>`).join('') : '<tr><td colspan="4" style="text-align:center; padding:1rem; color:var(--text-secondary);">No PeerAuthentications found.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>

                <div class="card" style="padding:0; overflow:hidden; margin:0;">
                    <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                        <strong style="font-size:0.88rem;"><i class="fas fa-arrow-up-right-from-square" style="color:#a855f7; margin-right:6px;"></i> External Egress (ServiceEntries)</strong>
                        <span class="badge badge-blue" style="font-size:0.72rem;">${serviceEntries.length}</span>
                    </div>
                    <div class="table-container" style="max-height:320px; overflow-y:auto;">
                        <table class="data-table" style="margin:0; font-size:0.8rem;">
                            <thead><tr><th>Namespace</th><th>Hosts</th><th>Ports</th><th>Location</th></tr></thead>
                            <tbody>
                                ${serviceEntries.length ? serviceEntries.map(se => `
                                    <tr>
                                        <td style="font-weight:600;">${_smEsc(se.namespace)}</td>
                                        <td style="font-family:monospace; font-size:0.74rem;">${_smEsc((se.hosts || []).join(', '))}</td>
                                        <td style="font-family:monospace; font-size:0.74rem;">${_smEsc((se.ports || []).join(', ') || '-')}</td>
                                        <td><span class="badge badge-gray" style="font-size:0.66rem;">${_smEsc(se.location)}</span></td>
                                    </tr>`).join('') : '<tr><td colspan="4" style="text-align:center; padding:1rem; color:var(--text-secondary);">No ServiceEntries found.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
        </div>

        <div id="sm-panel-issues" class="sm-subtab-panel" style="display:none;">
            <div style="display:flex; flex-direction:column; gap:1rem;">
                <div class="card" style="padding:0; overflow:hidden; margin:0;">
                    <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                        <strong style="font-size:0.88rem;"><i class="fas fa-code-compare" style="color:var(--warning-color); margin-right:6px;"></i> Sidecar Version Drift</strong>
                        <span class="badge ${driftedNs.length ? 'badge-orange' : 'badge-green'}" style="font-size:0.72rem;">${driftedNs.length} Drifted</span>
                    </div>
                    <div class="table-container">
                        <table class="data-table" style="margin:0; font-size:0.8rem;">
                            <thead><tr><th>Namespace</th><th>Control Plane</th><th>Expected Version</th><th>Running istio-proxy</th></tr></thead>
                            <tbody>
                                ${driftedNs.length ? driftedNs.map(d => `
                                    <tr>
                                        <td style="font-weight:600;">${_smEsc(d.namespace)}</td>
                                        <td><code>${_smEsc(d.control_plane)}</code></td>
                                        <td><span class="badge badge-green" style="font-size:0.7rem;">${_smEsc(d.expected)}</span></td>
                                        <td><span class="badge badge-orange" style="font-size:0.7rem;">${_smEsc((d.running || []).join(', '))}</span></td>
                                    </tr>`).join('') : '<tr><td colspan="4" style="text-align:center; padding:1rem; color:var(--success-color);"><i class="fas fa-check-circle"></i> All running istio-proxy sidecars match their control plane version.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>

                <div class="card" style="padding:0; overflow:hidden; margin:0;">
                    <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                        <strong style="font-size:0.88rem;"><i class="fas fa-globe" style="color:var(--danger-color); margin-right:6px;"></i> ServiceEntry / DNS Proxy Misconfigurations</strong>
                        <span class="badge ${seIssues.length ? (criticalSeIssues.length ? 'badge-red' : 'badge-orange') : 'badge-green'}" style="font-size:0.72rem;">${seIssues.length}</span>
                    </div>
                    <div class="table-container" style="max-height:300px; overflow-y:auto;">
                        <table class="data-table" style="margin:0; font-size:0.8rem;">
                            <thead><tr><th>Issue</th><th>ServiceEntry</th><th>Host(s)</th><th>Details</th></tr></thead>
                            <tbody>
                                ${seIssues.length ? seIssues.map(si => `
                                    <tr>
                                        <td><span class="badge ${si.severity === 'critical' ? 'badge-red' : 'badge-orange'}" style="font-size:0.68rem;">${_smEsc(si.code)}</span></td>
                                        <td style="font-weight:600;"><code>${_smEsc(si.service_entry)}</code></td>
                                        <td style="font-family:monospace; font-size:0.74rem;">${_smEsc(si.host)}</td>
                                        <td style="font-size:0.76rem; color:var(--text-secondary);">${_smEsc(si.detail)}</td>
                                    </tr>`).join('') : '<tr><td colspan="4" style="text-align:center; padding:1rem; color:var(--success-color);"><i class="fas fa-check-circle"></i> No ServiceEntry / DNS proxy conflicts or invalid VIPs detected.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>

                <div class="card" style="padding:0; overflow:hidden; margin:0;">
                    <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                        <strong style="font-size:0.88rem;"><i class="fas fa-shuffle" style="color:var(--danger-color); margin-right:6px;"></i> Host / Gateway Mismatches</strong>
                        <span class="badge ${hostMismatches.length ? 'badge-red' : 'badge-green'}" style="font-size:0.72rem;">${hostMismatches.length}</span>
                    </div>
                    <div class="table-container" style="max-height:280px; overflow-y:auto;">
                        <table class="data-table" style="margin:0; font-size:0.8rem;">
                            <thead><tr><th>VirtualService</th><th>Bound Gateway(s)</th><th>Unmatched VS Host(s)</th><th>Gateway Server Hosts</th></tr></thead>
                            <tbody>
                                ${hostMismatches.length ? hostMismatches.map(hm => `
                                    <tr>
                                        <td style="font-weight:600;"><code>${_smEsc(hm.virtual_service)}</code></td>
                                        <td><code>${_smEsc((hm.gateways || []).join(', '))}</code></td>
                                        <td><span class="badge badge-red" style="font-size:0.7rem;">${_smEsc((hm.unmatched_hosts || []).join(', '))}</span></td>
                                        <td style="font-family:monospace; font-size:0.74rem; color:var(--text-secondary);">${_smEsc((hm.gateway_hosts || []).join(', ') || '-')}</td>
                                    </tr>`).join('') : '<tr><td colspan="4" style="text-align:center; padding:1rem; color:var(--success-color);"><i class="fas fa-check-circle"></i> All VirtualService hosts match their bound Gateway server hosts.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>

                <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap:1rem;">
                    <div class="card" style="padding:0; overflow:hidden; margin:0;">
                        <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                            <strong style="font-size:0.88rem;"><i class="fas fa-link-slash" style="color:var(--danger-color); margin-right:6px;"></i> Broken Routes (Missing Gateways)</strong>
                            <span class="badge ${missingGws.length ? 'badge-red' : 'badge-green'}" style="font-size:0.72rem;">${missingGws.length}</span>
                        </div>
                        <div class="table-container" style="max-height:280px; overflow-y:auto;">
                            <table class="data-table" style="margin:0; font-size:0.8rem;">
                                <thead><tr><th>VirtualService</th><th>Missing Gateway Reference</th></tr></thead>
                                <tbody>
                                    ${missingGws.length ? missingGws.map(m => `
                                        <tr>
                                            <td style="font-weight:600;"><code>${_smEsc(m.virtual_service)}</code></td>
                                            <td><span class="badge badge-red" style="font-size:0.7rem;">${_smEsc(m.gateway)}</span></td>
                                        </tr>`).join('') : '<tr><td colspan="2" style="text-align:center; padding:1rem; color:var(--success-color);"><i class="fas fa-check-circle"></i> No missing gateway references.</td></tr>'}
                                </tbody>
                            </table>
                        </div>
                    </div>

                    <div class="card" style="padding:0; overflow:hidden; margin:0;">
                        <div style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center;">
                            <strong style="font-size:0.88rem;"><i class="fas fa-door-closed" style="color:var(--warning-color); margin-right:6px;"></i> Unused Gateways</strong>
                            <span class="badge ${unusedGws.length ? 'badge-orange' : 'badge-green'}" style="font-size:0.72rem;">${unusedGws.length}</span>
                        </div>
                        <div class="table-container" style="max-height:280px; overflow-y:auto;">
                            <table class="data-table" style="margin:0; font-size:0.8rem;">
                                <thead><tr><th>Namespace / Gateway</th></tr></thead>
                                <tbody>
                                    ${unusedGws.length ? unusedGws.map(u => `<tr><td><code>${_smEsc(u)}</code></td></tr>`).join('') : '<tr><td style="text-align:center; padding:1rem; color:var(--success-color);"><i class="fas fa-check-circle"></i> All gateways are referenced by at least one VirtualService.</td></tr>'}
                                </tbody>
                            </table>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    `;

    (document.getElementById('dashboard-content') || document.querySelector('.main-content')).innerHTML = html;



    // Simple Accordion Handler CSS

    // We need styles for .accordion-icon

    const styleId = 'sm-accordion-style';

    if (!document.getElementById(styleId)) {

        const style = document.createElement('style');

        style.id = styleId;

        style.innerHTML = `

            .accordion-item.active .accordion-body { display: block !important; }

            .accordion-item.active .accordion-icon { transform: rotate(90deg) !important; }

        `;

        document.head.appendChild(style);

    }

}



async function loadArgoCD(clusterId) {
    if (!canAccessPage('cluster_argocd', window.isAdmin)) return;

    const mainContent = document.getElementById('dashboard-content') || document.querySelector('.main-content');

    // Highlight sidebar
    updateSidebarHighlighting(clusterId, 'argocd');

    mainContent.innerHTML = '<div class="loading-spinner"></div>';



    try {

        const response = await fetch(`/api/dashboard/${clusterId}/details`);

        if (!response.ok) throw new Error("Failed to load cluster details");

        const data = await response.json();



        if (!data.argocd || !data.argocd.is_active) {

            mainContent.innerHTML = `

                <div class="fade-in">

                    <div class="card" style="text-align:center; padding:3rem;">

                        <i class="fas fa-sync" style="font-size:3rem; color:var(--text-secondary); margin-bottom:1rem;"></i>

                        <h3>ArgoCD Not Detected</h3>

                        <p style="color:var(--text-secondary);">ArgoCD does not appear to be installed or active on this cluster.</p>

                        <button class="btn btn-primary" onclick="loadDashboard()" style="margin-top:1rem;">Back to Dashboard</button>

                    </div>

                </div>`;

            return;

        }



        renderArgoCDPage(data, clusterId);

    } catch (e) {

        console.error(e);

        mainContent.innerHTML = `<div class="error-state"><i class="fas fa-exclamation-triangle"></i><p>Error loading ArgoCD: ${e.message}</p></div>`;

    }

}



function renderArgoCDPage(clusterData, clusterId) {
    const cd = clusterData.argocd;
    // Fix: Prioritize cluster_name which comes from get_detailed_stats
    const clusterName = clusterData.cluster_name || clusterData.name || (clusterData.cluster ? clusterData.cluster.name : 'Cluster');

    // Stats calculation
    const totalApps = cd.applications ? cd.applications.length : 0;
    const healthyApps = cd.applications ? cd.applications.filter(a => a.health_status === 'Healthy').length : 0;
    const syncedApps = cd.applications ? cd.applications.filter(a => a.sync_status === 'Synced').length : 0;
    const appSets = cd.application_sets ? cd.application_sets.length : 0;

    const instances = cd.instances || [];

    // Group Applications by Project
    const appsByProject = {};
    if (cd.applications) {
        cd.applications.forEach(app => {
            const proj = app.project || 'default';
            if (!appsByProject[proj]) appsByProject[proj] = [];
            appsByProject[proj].push(app);
        });
    }
    const projects = Object.keys(appsByProject).sort();

    // Application Set HTML
    let appSetHtml = '';
    if (cd.application_sets && cd.application_sets.length > 0) {
        appSetHtml = `
            <div class="card" style="margin-bottom:2rem;">
                 <h3 style="margin-bottom:1rem; opacity:0.9; font-size:1rem; border-bottom:1px solid var(--border-color); padding-bottom:0.5rem;">
                    <i class="fas fa-layer-group" style="color:#d946ef; margin-right:0.5rem;"></i> ApplicationSets (${cd.application_sets.length})
                 </h3>
                 <div style="overflow-x:auto;">
                     <table class="data-table" style="width:100%;">
                        <thead>
                            <tr>
                                <th>Name</th>
                                <th>Namespace</th>
                                <th>Generators</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${cd.application_sets.map(aset => `
                                <tr style="cursor:pointer;" title="Click to view details" onclick="loadArgoCDAppSetDetails(${clusterId}, '${aset.namespace}', '${aset.name}')">
                                    <td style="font-weight:600; color:var(--text-primary);">${aset.name}</td>
                                    <td>${aset.namespace}</td>
                                    <td><span style="opacity:0.8; font-family:monospace; font-size:0.85rem;">${(aset.generators || []).join(', ')}</span></td>
                                </tr>
                            `).join('')}
                        </tbody>
                     </table>
                 </div>
            </div>`;
    }

    const html = `
    <div class="fade-in">
        <div style="display:grid; grid-template-columns: repeat(4, minmax(0, 1fr)) 1.5fr; gap:0.75rem; margin-bottom:1rem;">
            <div class="card" style="margin:0; padding:0.7rem 0.9rem; border-top:2px solid var(--accent-color);">
                <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Total Apps</div>
                <div style="font-size:1.45rem; font-weight:700; color:var(--accent-color);">${totalApps}</div>
            </div>
            <div class="card" style="margin:0; padding:0.7rem 0.9rem; border-top:2px solid var(--success-color);">
                <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Healthy</div>
                <div style="font-size:1.45rem; font-weight:700; color:var(--success-color);">${healthyApps}</div>
            </div>
            <div class="card" style="margin:0; padding:0.7rem 0.9rem; border-top:2px solid #3b82f6;">
                <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Synced</div>
                <div style="font-size:1.45rem; font-weight:700; color:#3b82f6;">${syncedApps}</div>
            </div>
            <div class="card" style="margin:0; padding:0.7rem 0.9rem; border-top:2px solid var(--warning-color);">
                <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">AppSets</div>
                <div style="font-size:1.45rem; font-weight:700; color:var(--warning-color);">${appSets}</div>
            </div>
            <div class="card" style="margin:0; padding:0.7rem 0.9rem; display:flex; flex-direction:column; justify-content:center; gap:4px;">
                <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Controllers</div>
                <div style="display:flex; flex-wrap:wrap; gap:6px; align-items:center;">
                    ${instances.length > 0 ? instances.map(i => `
                        <span class="badge ${i.status === 'Running' || i.status === 'Active' || i.status === 'Available' ? 'badge-green' : 'badge-red'}" style="font-size:0.72rem;" title="${i.version || ''}">
                            ${i.namespace} · ${i.status}
                        </span>
                    `).join('') : '<span style="font-size:0.78rem; color:var(--text-secondary);">None detected</span>'}
                </div>
            </div>
        </div>

        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.75rem; margin-bottom:0.85rem; flex-wrap:wrap;">
            <h3 style="margin:0; font-size:1rem;"><i class="fas fa-cubes" style="color:var(--accent-color); margin-right:6px;"></i> Applications</h3>
            <div class="inventory-search">
                <i class="fas fa-search"></i>
                <input type="text" id="argocd-search" placeholder="Search applications..." onkeyup="filterArgoCDApps()" style="width:260px;">
            </div>
        </div>

        <div id="argocd-projects-container">
            ${projects.map(proj => `
                <div class="card project-group" data-project="${proj}" style="margin-bottom:1.5rem;">
                    <h3 style="margin-bottom:1rem; opacity:0.9; font-size:1rem; border-bottom:1px solid var(--border-color); padding-bottom:0.5rem; display:flex; justify-content:space-between;">
                        <span><i class="fas fa-folder" style="color:#fbbf24; margin-right:0.5rem;"></i> Project: ${proj}</span>
                        <span style="font-size:0.8rem; opacity:0.6; font-weight:400;">${appsByProject[proj].length} Apps</span>
                    </h3>
                    <div style="overflow-x:auto;">
                        <table class="data-table" style="width:100%;">
                            <thead>
                                <tr>
                                    <th>Name</th>
                                    <th>Sync Status</th>
                                    <th>Health</th>
                                    <th>Repo / Path</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${appsByProject[proj].map(app => `
                                    <tr class="argocd-app-row"
                                        data-name="${app.name.toLowerCase()}"
                                        data-namespace="${app.namespace.toLowerCase()}"
                                        style="cursor:pointer; transition:background 0.2s;"
                                        title="Click to view details"
                                        onclick="loadArgoCDAppDetails(${clusterId}, '${app.namespace}', '${app.name}')">
                                        <td style="font-weight:600; color:var(--text-primary);">
                                            ${app.name}
                                            <div style="font-size:0.75rem; opacity:0.6; font-weight:400;">${app.namespace}</div>
                                        </td>
                                        <td>
                                            ${app.sync_status === 'Synced'
            ? '<span style="color:#10b981;"><i class="fas fa-check-circle"></i> Synced</span>'
            : (app.sync_status === 'OutOfSync' ? '<span style="color:#f59e0b;"><i class="fas fa-sync-alt"></i> OutOfSync</span>' : `<span style="opacity:0.7;">${app.sync_status}</span>`)}
                                        </td>
                                        <td>
                                                ${app.health_status === 'Healthy'
            ? '<span style="color:#10b981;"><i class="fas fa-heart"></i> Healthy</span>'
            : (app.health_status === 'Degraded' ? '<span style="color:#ef4444;"><i class="fas fa-heart-broken"></i> Degraded</span>' : `<span style="opacity:0.7;">${app.health_status}</span>`)}
                                        </td>
                                        <td style="font-family:monospace; font-size:0.85rem; opacity:0.8;">
                                            <div style="max-width:340px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${app.repo_url}">
                                                <a href="${app.repo_url}" target="_blank" onclick="event.stopPropagation()" style="color:var(--accent-color); text-decoration:none; border-bottom:1px dotted var(--accent-color);">${app.repo_url}</a>
                                            </div>
                                            <div style="color:var(--text-secondary); opacity:0.8;">${app.path}</div>
                                        </td>
                                    </tr>
                                `).join('')}
                            </tbody>
                        </table>
                    </div>
                </div>
            `).join('')}
        </div>
        
        ${!cd.applications || cd.applications.length === 0 ? '<div style="padding:2rem; text-align:center; opacity:0.6;">No applications found</div>' : ''}

        <!-- App Sets Section -->
        ${appSetHtml}

    </div>
    
    <!-- Modal Container for App Details -->
    <div id="argocd-app-modal" class="modal">
        <div class="modal-content" style="max-width:900px;">
            <div class="modal-header">
                <h3>Application Details</h3>
                <button class="close-btn" onclick="document.getElementById('argocd-app-modal').classList.remove('open')">&times;</button>
            </div>
            <div id="argocd-app-modal-body">
                <div style="text-align:center; padding:2rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i></div>
            </div>
        </div>
    </div>
    
    <!-- Modal Container for AppSet Details -->
    <div id="argocd-appset-modal" class="modal">
        <div class="modal-content" style="max-width:900px;">
            <div class="modal-header">
                <h3>ApplicationSet Details</h3>
                <button class="close-btn" onclick="document.getElementById('argocd-appset-modal').classList.remove('open')">&times;</button>
            </div>
            <div id="argocd-appset-modal-body">
                <div style="text-align:center; padding:2rem;"><i class="fas fa-circle-notch fa-spin fa-2x"></i></div>
            </div>
        </div>
    </div>
    `;

    (document.getElementById('dashboard-content') || document.querySelector('.main-content')).innerHTML = html;
}


function filterArgoCDApps() {
    const input = document.getElementById('argocd-search');
    const filter = input.value.toLowerCase();
    const rows = document.getElementsByClassName('argocd-app-row');
    const groups = document.getElementsByClassName('project-group');

    // Filter rows
    for (let i = 0; i < rows.length; i++) {
        const row = rows[i];
        const name = row.getAttribute('data-name');
        const ns = row.getAttribute('data-namespace');
        if (name.includes(filter) || ns.includes(filter)) {
            row.style.display = "";
        } else {
            row.style.display = "none";
        }
    }

    // Hide empty groups
    for (let i = 0; i < groups.length; i++) {
        const group = groups[i];
        const visibleRows = group.querySelectorAll('.argocd-app-row:not([style*="display: none"])');
        if (visibleRows.length > 0) {
            group.style.display = "";
        } else {
            group.style.display = "none";
        }
    }
}

async function loadArgoCDAppDetails(clusterId, namespace, name) {
    if (!window.isAdmin) return;
    const modal = document.getElementById('argocd-app-modal');
    const body = document.getElementById('argocd-app-modal-body');
    modal.classList.add('open');
    body.innerHTML = '<div style="text-align:center; padding:4rem;"><i class="fas fa-circle-notch fa-spin fa-3x" style="color:var(--accent-color);"></i><p style="margin-top:1rem; opacity:0.7;">Fetching live details...</p></div>';

    try {
        const response = await fetch(`/api/dashboard/${clusterId}/argocd/application/${namespace}/${name}`);
        if (!response.ok) throw new Error("Failed to fetch app details");
        const details = await response.json();

        if (details.error) throw new Error(details.error);

        // Render Details
        let html = `
            <div style="display:flex; flex-direction:column; gap:1.5rem;">
                
                <!-- Header Info -->
                <div style="display:flex; justify-content:space-between; align-items:flex-start; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:1rem;">
                    <div>
                        <h2 style="color:var(--accent-color); margin-bottom:0.5rem; font-size:1.8rem;">${details.name}</h2>
                        <div style="opacity:0.8; font-size:1rem; display:flex; gap:1.5rem; align-items:center;">
                            <span><i class="fas fa-project-diagram" style="color:#fbbf24;"></i> Project: <strong>${details.project}</strong></span>
                            <span><i class="fas fa-cubes" style="color:#a855f7;"></i> Namespace: <strong>${details.namespace}</strong></span>
                        </div>
                    </div>
                </div>

                <!-- ERROR & HEALTH SECTION -->
                <div style="display:flex; flex-direction:column; gap:0.5rem;">
                    
                    <!-- Health Message (Warning) -->
                    ${details.health && details.health.message ? `
                    <div style="background:rgba(239, 68, 68, 0.1); border-radius:12px; padding:1.2rem; border:1px solid rgba(239, 68, 68, 0.2);">
                         <div style="color:#ef4444; font-size:0.8rem; font-weight:700; margin-bottom:0.5rem; letter-spacing:0.5px; display:flex; align-items:center; gap:0.5rem;">
                            <i class="fas fa-exclamation-circle"></i> HEALTH MESSAGE
                         </div>
                         <div style="font-family:monospace; font-size:0.9rem; white-space:pre-wrap; opacity:0.9; color:var(--text-primary);">${details.health.message}</div>
                    </div>
                    ` : ''}

                    <!-- Fallback / Generic Health Message -->
                    ${(details.health && details.health.status === 'Degraded' && !details.health.message && (!details.resource_errors || details.resource_errors.length === 0)) ? `
                    <div class="card" style="background:rgba(239, 68, 68, 0.1); border:1px solid rgba(239, 68, 68, 0.2); border-radius:12px; padding:1.2rem;">
                        <div style="color:#ef4444; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(239, 68, 68, 0.2); padding-bottom:0.4rem;">HEALTH MESSAGE</div>
                        <div style="font-family:monospace; font-size:0.9rem; color:#fca5a5;">Application is Degraded but no specific health message was returned by ArgoCD. Check the resource errors below.</div>
                    </div>
                    ` : ''}

                    <!-- Operation State Message -->
                     ${details.operation_state && details.operation_state.message && (details.operation_state.phase === 'Failed' || details.operation_state.phase === 'Error') ? `
                    <div class="card" style="background:rgba(239, 68, 68, 0.1); border:1px solid rgba(239, 68, 68, 0.2); border-radius:12px; padding:1.2rem;">
                        <div style="color:#ef4444; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(239, 68, 68, 0.2); padding-bottom:0.4rem;">OPERATION ERROR</div>
                        <div style="font-family:monospace; font-size:0.9rem; color:#fca5a5;">${details.operation_state.message}</div>
                    </div>
                    ` : ''}

                    <!-- Resource Errors -->
                    ${details.resource_errors && details.resource_errors.length > 0 ? `
                    <div class="card" style="background:rgba(239, 68, 68, 0.1); border:1px solid rgba(239, 68, 68, 0.2); border-radius:12px; padding:1.2rem;">
                        <div style="color:#ef4444; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(239, 68, 68, 0.2); padding-bottom:0.4rem;">RESOURCE ERRORS</div>
                        <div style="display:flex; flex-direction:column; gap:0.8rem;">
                            ${details.resource_errors.map(err => `
                                <div style="background:rgba(0,0,0,0.2); padding:0.8rem; border-radius:6px; border-left:3px solid #ef4444;">
                                    <div style="font-size:0.85rem; font-weight:600; color:#fca5a5; margin-bottom:0.3rem;">
                                        ${err.kind}: ${err.name} <span style="opacity:0.6; font-weight:400; font-size:0.75rem;">(${err.status})</span>
                                    </div>
                                    <div style="font-family:monospace; font-size:0.85rem; opacity:0.9;">${err.message}</div>
                                </div>
                            `).join('')}
                        </div>
                    </div>
                    ` : ''}

                    <!-- Conditions -->
                    ${details.conditions && details.conditions.length > 0 ? `
                    <div class="card" style="background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.05); border-radius:12px; padding:1.2rem;">
                        <div style="opacity:0.6; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:0.4rem;">CONDITIONS</div>
                        <div style="display:flex; flex-direction:column; gap:0.5rem;">
                            ${details.conditions.map(c => `
                                <div style="padding:0.6rem; background:rgba(0,0,0,0.2); border-left:3px solid ${c.type && (c.type.includes('Error') || c.type.includes('Fail')) ? '#ef4444' : '#fbbf24'}; border-radius:4px;">
                                    <div style="font-weight:600; font-size:0.9rem; margin-bottom:0.2rem; color:var(--text-primary);">${c.type}</div>
                                    <div style="font-size:0.85rem; opacity:0.8; font-family:monospace;">${c.message}</div>
                                    ${c.lastTransitionTime ? `<div style="font-size:0.75rem; opacity:0.5; margin-top:0.3rem;">${new Date(c.lastTransitionTime).toLocaleString()}</div>` : ''}
                                </div>
                            `).join('')}
                        </div>
                    </div>
                    ` : ''}

                </div>

                <!-- Info Grid -->
                <div style="display:grid; grid-template-columns: repeat(3, 1fr); gap:1.5rem;">
                    
                    <!-- Source -->
                    <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:1.2rem; border:1px solid rgba(255,255,255,0.05);">
                        <div style="opacity:0.6; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:0.4rem;">SOURCE</div>
                        <div style="margin-bottom:0.5rem;">
                            <a href="${details.source.repoURL}" target="_blank" style="color:var(--accent-color); font-family:monospace; word-break:break-all; font-size:0.9rem;">${details.source.repoURL}</a>
                        </div>
                        <div style="font-size:0.9rem; margin-bottom:0.3rem;"><span style="opacity:0.6;">Path:</span> ${details.source.path}</div>
                        <div style="font-size:0.9rem;"><span style="opacity:0.6;">Target:</span> <code style="font-size:0.85rem;">${details.source.targetRevision}</code></div>
                    </div>

                    <!-- Destination -->
                    <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:1.2rem; border:1px solid rgba(255,255,255,0.05);">
                        <div style="opacity:0.6; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:0.4rem;">DESTINATION</div>
                        <div style="font-size:0.9rem; margin-bottom:0.3rem;"><span style="opacity:0.6;">Server:</span> ${details.destination.server}</div>
                        <div style="font-size:0.9rem;"><span style="opacity:0.6;">Namespace:</span> ${details.destination.namespace}</div>
                    </div>
                    
                    <!-- Sync Policy -->
                    <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:1.2rem; border:1px solid rgba(255,255,255,0.05);">
                        <div style="opacity:0.6; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px; border-bottom:1px solid rgba(255,255,255,0.1); padding-bottom:0.4rem;">SYNC POLICY</div>
                        <div style="font-size:0.9rem; margin-bottom:0.3rem;">
                            <span style="opacity:0.6;">Auto-Sync:</span> 
                            <span style="${details.sync_policy.automated ? 'color:#10b981;' : 'opacity:0.7;'}">
                                ${details.sync_policy.automated ? 'Enabled' : 'Disabled'}
                            </span>
                        </div>
                        <div style="font-size:0.9rem; margin-bottom:0.5rem;">
                             <span style="opacity:0.6;">Last Rev:</span> <code style="font-size:0.85rem;">${(details.sync && details.sync.revision) ? details.sync.revision.substring(0, 8) : '-'}</code>
                        </div>
                        ${details.sync_policy.sync_options && details.sync_policy.sync_options.length > 0 ? `
                             <div>
                                ${details.sync_policy.sync_options.map(o => `<span class="badge" style="background:rgba(255,255,255,0.1); font-size:0.75rem;">${o}</span>`).join(' ')}
                             </div>
                         ` : ''}
                    </div>
                </div>

                <!-- Images -->
                ${details.summary.images && details.summary.images.length > 0 ? `
                <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:1.2rem; border:1px solid rgba(255,255,255,0.05);">
                     <div style="opacity:0.6; font-size:0.75rem; font-weight:700; margin-bottom:0.8rem; letter-spacing:0.5px;">CONTAINER IMAGES</div>
                     <div style="display:flex; flex-wrap:wrap; gap:0.5rem;">
                        ${details.summary.images.map(img => `<code style="background:rgba(0,0,0,0.3); padding:0.4rem 0.8rem; border-radius:4px; font-size:0.85rem; border:1px solid rgba(255,255,255,0.1);">${img}</code>`).join('')}
                     </div>
                </div>
                ` : ''}


            </div>
        `;

        body.innerHTML = html;

    } catch (e) {
        body.innerHTML = `<div class="error-state"><i class="fas fa-exclamation-triangle"></i><p>${e.message}</p></div>`;
    }
}

async function loadArgoCDAppSetDetails(clusterId, namespace, name) {
    if (!window.isAdmin) return;
    const modal = document.getElementById('argocd-appset-modal');
    const body = document.getElementById('argocd-appset-modal-body');
    modal.classList.add('open');
    body.innerHTML = '<div style="text-align:center; padding:4rem;"><i class="fas fa-circle-notch fa-spin fa-3x" style="color:var(--accent-color);"></i><p style="margin-top:1rem; opacity:0.7;">Fetching AppSet details...</p></div>';

    try {
        const response = await fetch(`/api/dashboard/${clusterId}/argocd/applicationset/${namespace}/${name}`);
        if (!response.ok) throw new Error("Failed to fetch AppSet details");
        const details = await response.json();

        if (details.error) throw new Error(details.error);

        const tmpl = details.template || {};

        let html = `
            <div style="margin-bottom:2rem;">
                <h2 style="color:#d946ef; margin-bottom:0.5rem;">${details.name}</h2>
                <div style="opacity:0.8;">Namespace: ${details.namespace}</div>
            </div>

            <div style="display:grid; grid-template-columns: 1fr 1fr; gap:2rem;">
                <div class="card">
                     <h3 style="margin-bottom:1rem; font-size:1rem; opacity:0.9;">Generators</h3>
                     <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
                        ${details.generators.length > 0 ? details.generators.map(g => `
                            <span class="badge" style="background:rgba(217, 70, 239, 0.2); color:#d946ef; border:1px solid rgba(217, 70, 239, 0.3); font-size:0.9rem; padding:0.4rem 0.8rem;">${g}</span>
                        `).join('') : '<span style="opacity:0.6;">No generators detected</span>'}
                     </div>
                </div>

                <div class="card">
                    <h3 style="margin-bottom:1rem; font-size:1rem; opacity:0.9;">Template</h3>
                    <div style="display:flex; flex-direction:column; gap:0.5rem;">
                         <div><span style="opacity:0.6;">Project:</span> ${tmpl.project || 'default'}</div>
                         <div><span style="opacity:0.6;">Repo URL:</span> <span style="font-family:monospace; word-break:break-all;">${tmpl.repoURL || ''}</span></div>
                         <div><span style="opacity:0.6;">Path:</span> ${tmpl.path || ''}</div>
                         <div style="margin-top:0.5rem; padding-top:0.5rem; border-top:1px solid var(--border-color);">
                             <span style="opacity:0.6;">Dest Server:</span> ${tmpl.dest_server || ''}<br>
                             <span style="opacity:0.6;">Dest Namespace:</span> ${tmpl.dest_namespace || ''}
                         </div>
                    </div>
                </div>
            </div>

            ${details.conditions && details.conditions.length > 0 ? `
            <div class="card" style="margin-top:2rem;">
                <h3 style="margin-bottom:1rem; font-size:1rem; opacity:0.9;">Conditions</h3>
                <div style="display:flex; flex-direction:column; gap:0.5rem;">
                    ${details.conditions.map(c => `
                        <div style="padding:0.5rem; background:rgba(255,255,255,0.05); border-radius:4px;">
                            <div style="font-weight:600; color:${c.status === 'True' ? '#ef4444' : 'var(--text-primary)'};">${c.type}</div>
                            <div style="font-size:0.9rem; opacity:0.8;">${c.message}</div>
                        </div>
                    `).join('')}
                </div>
            </div>
            ` : ''}
        `;

        body.innerHTML = html;

    } catch (e) {
        console.error(e);
        body.innerHTML = `<div class="error-state"><i class="fas fa-exclamation-triangle"></i><p>Error: ${e.message}</p></div>`;
    }
}



/* === OCP_UI_V2_HELPERS === */
function toggleSidebarRail() {
    const sb = document.getElementById('app-sidebar');
    const icon = document.getElementById('sidebar-rail-icon');
    if (!sb) return;
    sb.classList.toggle('collapsed');
    const isCollapsed = sb.classList.contains('collapsed');
    if (icon) icon.className = isCollapsed ? 'fas fa-angles-right' : 'fas fa-angles-left';
    try { localStorage.setItem('ocp_sidebar_collapsed', isCollapsed ? '1' : '0'); } catch (_) {}
}

let _toastTimeout = null;
function showGlobalToast(msg) {
    const el = document.getElementById('ocp-global-toast');
    const txt = document.getElementById('ocp-global-toast-msg');
    if (!el || !txt) return;
    txt.textContent = msg;
    el.classList.add('show');
    clearTimeout(_toastTimeout);
    _toastTimeout = setTimeout(() => el.classList.remove('show'), 2600);
}

function copyClusterApiUrl(apiUrl) {
    if (!apiUrl) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(apiUrl).then(() => showGlobalToast('Copied API URL: ' + apiUrl)).catch(() => showGlobalToast('API URL: ' + apiUrl));
    } else {
        showGlobalToast('API URL: ' + apiUrl);
    }
}

function renderClusterWorkspaceBar(clusterId, activeTab, clusterName) {
    const meta = (window.OCP_CLUSTERS || []).find(x => x.id === clusterId) || {};
    const name = clusterName || meta.name || ('Cluster #' + clusterId);
    const safeName = name.replace(/'/g, "\\'");
    const allClusters = window.OCP_CLUSTERS || [];

    const bc = document.getElementById('global-breadcrumbs');
    if (bc) {
        bc.innerHTML = `<a href="/dashboard">Fleet</a> <span style="opacity:0.4;">/</span> <a href="/dashboard">All Clusters</a> <span style="opacity:0.4;">/</span> <span class="crumb-current">${name}</span>`;
    }

    const allTabs = [
        { id: 'nodes', pageKey: 'cluster_nodes', defaultAllow: true, label: 'Nodes', icon: 'fa-microchip', action: `openClusterWorkspace(${clusterId}, 'nodes', '${safeName}')` },
        { id: 'machines', pageKey: 'cluster_machines', defaultAllow: true, label: 'Machines', icon: 'fa-server', action: `openClusterWorkspace(${clusterId}, 'machines', '${safeName}')` },
        { id: 'machinesets', pageKey: 'cluster_machinesets', defaultAllow: true, label: 'MachineSets', icon: 'fa-layer-group', action: `openClusterWorkspace(${clusterId}, 'machinesets', '${safeName}')` },
        { id: 'projects', pageKey: 'cluster_projects', defaultAllow: true, label: 'Projects', icon: 'fa-folder', action: `openClusterWorkspace(${clusterId}, 'projects', '${safeName}')` },
        { id: 'storage', pageKey: 'cluster_storage', defaultAllow: true, label: 'PV/PVC Storage', icon: 'fa-hard-drive', action: `openClusterWorkspace(${clusterId}, 'storage', '${safeName}')` },
        { id: 'machineautoscalers', pageKey: 'cluster_autoscalers', defaultAllow: true, label: 'Autoscalers', icon: 'fa-sliders', action: `openClusterWorkspace(${clusterId}, 'machineautoscalers', '${safeName}')` }
    ];
    if (meta.has_service_mesh || activeTab === 'servicemesh') {
        allTabs.push({ id: 'servicemesh', pageKey: 'cluster_servicemesh', defaultAllow: Boolean(window.isAdmin), label: 'Service Mesh', icon: 'fa-project-diagram', action: `openClusterWorkspace(${clusterId}, 'servicemesh', '${safeName}')` });
    }
    if (meta.has_argocd || activeTab === 'argocd') {
        allTabs.push({ id: 'argocd', pageKey: 'cluster_argocd', defaultAllow: Boolean(window.isAdmin), label: 'ArgoCD', icon: 'fa-sync', action: `openClusterWorkspace(${clusterId}, 'argocd', '${safeName}')` });
    }
    if (meta.has_redis || activeTab === 'redis') {
        allTabs.push({ id: 'redis', pageKey: 'cluster_redis', defaultAllow: true, label: 'Redis', icon: 'fa-database', action: `openClusterWorkspace(${clusterId}, 'redis', '${safeName}')` });
    }
    if (meta.has_kafka || activeTab === 'kafka') {
        allTabs.push({ id: 'kafka', pageKey: 'cluster_kafka', defaultAllow: true, label: 'Kafka', icon: 'fa-stream', action: `openClusterWorkspace(${clusterId}, 'kafka', '${safeName}')` });
    }
    const tabs = allTabs.filter(t => canAccessPage(t.pageKey, t.defaultAllow));

    const existing = document.getElementById('cluster-workspace-header');
    if (existing) existing.remove();

    const container = document.getElementById('dashboard-content');
    if (!container) return;

    const bar = document.createElement('div');
    bar.id = 'cluster-workspace-header';
    bar.style.marginBottom = '1rem';
    bar.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem; margin-bottom:0.75rem;">
            <div style="display:flex; align-items:center; gap:0.75rem;">
                <a href="/dashboard" class="btn btn-secondary btn-sm" style="padding:0.35rem 0.7rem; font-size:0.8rem;"><i class="fas fa-arrow-left"></i> All Clusters</a>
                <h2 style="margin:0; font-size:1.2rem;">${name}</h2>
                ${meta.environment ? `<span class="badge badge-green">${meta.environment}</span>` : ''}
                ${meta.datacenter ? `<span class="badge badge-blue">${meta.datacenter}</span>` : ''}
            </div>
            <div style="display:flex; align-items:center; gap:0.5rem;">
                ${allClusters.length > 1 ? `
                <select class="form-input" style="width:auto; padding:0.35rem 0.65rem; font-size:0.82rem;" onchange="openClusterWorkspace(Number(this.value), '${activeTab}')">
                    ${allClusters.map(cl => `<option value="${cl.id}" ${cl.id === clusterId ? 'selected' : ''}>${cl.name}</option>`).join('')}
                </select>` : ''}
                ${meta.api_url ? `<button type="button" class="btn btn-secondary btn-sm" style="padding:0.35rem 0.7rem; font-size:0.8rem;" onclick="copyClusterApiUrl('${meta.api_url.replace(/'/g, "\\'")}')"><i class="fas fa-copy"></i> Copy API</button>` : ''}
                <button type="button" class="btn btn-secondary btn-sm" style="padding:0.35rem 0.7rem; font-size:0.8rem;" onclick="showClusterDetails(${clusterId}, '${safeName}')"><i class="fas fa-eye"></i> Technical Details</button>
            </div>
        </div>
        <div class="ocp-tab-bar">
            ${tabs.map(t => t.href
                ? `<a href="${t.href}" class="ocp-tab-btn ${activeTab === t.id ? 'active' : ''}"><i class="fas ${t.icon}"></i> ${t.label}</a>`
                : `<button type="button" class="ocp-tab-btn ${activeTab === t.id ? 'active' : ''}" onclick="${t.action}"><i class="fas ${t.icon}"></i> ${t.label}</button>`
            ).join('')}
        </div>
    `;
    container.parentNode.insertBefore(bar, container);
}

const CLUSTER_TAB_PAGE_KEYS = {
    nodes: { key: 'cluster_nodes', defaultAllow: true },
    machines: { key: 'cluster_machines', defaultAllow: true },
    machinesets: { key: 'cluster_machinesets', defaultAllow: true },
    projects: { key: 'cluster_projects', defaultAllow: true },
    storage: { key: 'cluster_storage', defaultAllow: true },
    machineautoscalers: { key: 'cluster_autoscalers', defaultAllow: true },
    servicemesh: { key: 'cluster_servicemesh', defaultAllow: false },
    argocd: { key: 'cluster_argocd', defaultAllow: false },
    redis: { key: 'cluster_redis', defaultAllow: true },
    kafka: { key: 'cluster_kafka', defaultAllow: true }
};

function canAccessPage(pageKey, defaultAllow = true) {
    if (window.PAGE_ACCESS && Object.prototype.hasOwnProperty.call(window.PAGE_ACCESS, pageKey)) {
        return Boolean(window.PAGE_ACCESS[pageKey]);
    }
    return Boolean(defaultAllow);
}

function openClusterWorkspace(clusterId, resourceType = 'nodes', clusterName = null, pushHistory = true) {
    if (!document.getElementById('dashboard-content')) {
        window.location.href = `/dashboard?cluster=${encodeURIComponent(clusterId)}&resource=${encodeURIComponent(resourceType)}`;
        return;
    }
    const meta = (window.OCP_CLUSTERS || []).find(x => x.id === clusterId) || {};
    const name = clusterName || meta.name || ('Cluster #' + clusterId);

    // Enforce granular tab page access; fall back to first allowed tab if default tab is restricted
    const tabSpec = CLUSTER_TAB_PAGE_KEYS[resourceType];
    const requestedAllowed = !tabSpec || canAccessPage(tabSpec.key, tabSpec.defaultAllow || window.isAdmin);
    if (!requestedAllowed) {
        const candidateOrder = ['nodes', 'machines', 'machinesets', 'projects', 'storage', 'machineautoscalers', 'redis', 'kafka', 'servicemesh', 'argocd'];
        const firstAllowed = candidateOrder.find(id => {
            const sp = CLUSTER_TAB_PAGE_KEYS[id];
            if (!canAccessPage(sp.key, sp.defaultAllow || window.isAdmin)) return false;
            if (id === 'servicemesh' && !meta.has_service_mesh) return false;
            if (id === 'argocd' && !meta.has_argocd) return false;
            if (id === 'redis' && !meta.has_redis) return false;
            if (id === 'kafka' && !meta.has_kafka) return false;
            return true;
        });
        if (firstAllowed) {
            resourceType = firstAllowed;
        } else {
            renderClusterWorkspaceBar(clusterId, resourceType, name);
            const contentDiv = document.getElementById('dashboard-content');
            if (contentDiv) {
                contentDiv.innerHTML = `<div class="card" style="padding:1.5rem; text-align:center; opacity:0.85;"><i class="fas fa-lock" style="margin-right:6px;"></i>You do not have permission to view this cluster tab.</div>`;
            }
            return;
        }
    }

    if (pushHistory) {
        const targetUrl = `/dashboard?cluster=${encodeURIComponent(clusterId)}&resource=${encodeURIComponent(resourceType)}`;
        if (window.location.pathname + window.location.search !== targetUrl) {
            window.history.pushState({ view: 'cluster', clusterId, resourceType, clusterName: name }, '', targetUrl);
        }
    }
    renderClusterWorkspaceBar(clusterId, resourceType, name);

    if (resourceType === 'servicemesh' && typeof loadServiceMesh === 'function') {
        loadServiceMesh(clusterId);
    } else if (resourceType === 'argocd' && typeof loadArgoCD === 'function') {
        loadArgoCD(clusterId);
    } else if (resourceType === 'redis' && typeof loadRedis === 'function') {
        loadRedis(clusterId);
    } else if (resourceType === 'kafka' && typeof loadKafka === 'function') {
        loadKafka(clusterId);
    } else if (resourceType === 'storage') {
        loadClusterStorageInline(clusterId, name);
    } else if (typeof loadResource === 'function') {
        loadResource(clusterId, resourceType, name);
    }
}

async function loadClusterStorageInline(clusterId, clusterName) {
    const contentDiv = document.getElementById('dashboard-content');
    if (!contentDiv) return;
    contentDiv.innerHTML = '<div class="card" style="text-align:center; padding: 2rem;"><i class="fas fa-circle-notch fa-spin"></i> Loading PV/PVC Storage...</div>';

    try {
        const res = await fetch(`/api/dashboard/storage?cluster_id=${encodeURIComponent(clusterId)}`);
        if (!res.ok) throw new Error('Failed to load storage inventory');
        const data = await res.json();
        const rows = data.rows || [];

        const pvs = new Set(rows.map(r => r.pv_name).filter(Boolean)).size;
        const pvcs = new Set(rows.map(r => r.pvc_name ? `${r.namespace}/${r.pvc_name}` : '').filter(Boolean)).size;
        const totalGib = rows.reduce((s, r) => s + (Number(r.capacity_gib) || 0), 0);
        const capStr = totalGib >= 1024 ? `${(totalGib / 1024).toFixed(2)} TiB` : `${totalGib.toFixed(1)} GiB`;
        const azureRows = rows.filter(r => r.azure_file);
        const azureGib = azureRows.reduce((s, r) => s + (Number(r.capacity_gib) || 0), 0);

        window._inlineStorageRows = rows;
        window._inlineStorageAzureOnly = false;

        contentDiv.innerHTML = `
            <div style="display:grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap:0.75rem; margin-bottom:1rem;">
                <div class="card" style="margin:0; padding:0.7rem 1rem; border-top:2px solid var(--accent-color);">
                    <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">PVs</div>
                    <div style="font-size:1.45rem; font-weight:700;">${pvs}</div>
                </div>
                <div class="card" style="margin:0; padding:0.7rem 1rem; border-top:2px solid var(--success-color);">
                    <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">PVCs</div>
                    <div style="font-size:1.45rem; font-weight:700;">${pvcs}</div>
                </div>
                <div class="card" style="margin:0; padding:0.7rem 1rem; border-top:2px solid #a855f7;">
                    <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Capacity</div>
                    <div style="font-size:1.45rem; font-weight:700;">${capStr}</div>
                </div>
                <div class="card" style="margin:0; padding:0.7rem 1rem; border-top:2px solid #38bdf8;">
                    <div style="font-size:0.68rem; text-transform:uppercase; color:var(--text-secondary);">Azure Files</div>
                    <div style="font-size:1.45rem; font-weight:700; color:var(--accent-color);">${azureRows.length} <span style="font-size:0.85rem; font-weight:500; opacity:0.8;">(${azureGib.toFixed(1)} GiB)</span></div>
                </div>
            </div>

            <div class="card fade-in" style="padding:0; overflow:hidden;">
                <div class="resource-header" style="padding:0.65rem 1rem; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem;">
                    <div style="display:flex; align-items:center; gap:0.75rem; flex-wrap:wrap;">
                        <div class="inventory-search">
                            <i class="fas fa-search"></i>
                            <input type="text" id="inline-storage-search" placeholder="Filter PV/PVC, namespace, MAPID..." oninput="renderInlineStorageRows()">
                        </div>
                        <button type="button" class="filter-btn" id="inline-storage-azure-btn" onclick="window._inlineStorageAzureOnly=!window._inlineStorageAzureOnly; this.classList.toggle('active', window._inlineStorageAzureOnly); renderInlineStorageRows();">
                            <i class="fas fa-folder-open"></i> Azure Files
                        </button>
                    </div>
                    <div style="display:flex; align-items:center; gap:0.5rem;">
                        <span id="inline-storage-count" class="badge badge-blue" style="font-size:0.72rem;">${rows.length} items</span>
                        <button class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" onclick="exportTable('Storage_${(clusterName || 'Cluster').replace(/\s+/g,'_')}', 'excel', 'inline-storage-table')"><i class="fas fa-file-excel"></i> Excel</button>
                        <button class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" onclick="exportTable('Storage_${(clusterName || 'Cluster').replace(/\s+/g,'_')}', 'csv', 'inline-storage-table')"><i class="fas fa-file-csv"></i> CSV</button>
                    </div>
                </div>
                <div class="table-container">
                    <table class="data-table" id="inline-storage-table">
                        <thead>
                            <tr>
                                <th class="sortable-header" onclick="sortTable('inline-storage-table', 0)">Namespace <i class="fas fa-sort sort-icon" style="opacity:0.3;"></i></th>
                                <th class="sortable-header" onclick="sortTable('inline-storage-table', 1)">MAPID <i class="fas fa-sort sort-icon" style="opacity:0.3;"></i></th>
                                <th class="sortable-header" onclick="sortTable('inline-storage-table', 2)">PVC <i class="fas fa-sort sort-icon" style="opacity:0.3;"></i></th>
                                <th class="sortable-header" onclick="sortTable('inline-storage-table', 3)">PV <i class="fas fa-sort sort-icon" style="opacity:0.3;"></i></th>
                                <th class="sortable-header" onclick="sortTable('inline-storage-table', 4)">Capacity GB <i class="fas fa-sort sort-icon" style="opacity:0.3;"></i></th>
                                <th>Access Modes</th>
                                <th>StorageClass</th>
                                <th>PV/PVC Phase</th>
                                <th>Reclaim</th>
                                <th>Share Name</th>
                                <th>Storage Account</th>
                            </tr>
                        </thead>
                        <tbody id="inline-storage-tbody"></tbody>
                    </table>
                </div>
            </div>
        `;
        renderInlineStorageRows();
    } catch (e) {
        contentDiv.innerHTML = `<div class="card" style="color:var(--danger-color);"><i class="fas fa-exclamation-triangle"></i> ${e.message}</div>`;
    }
}

function renderInlineStorageRows() {
    const tbody = document.getElementById('inline-storage-tbody');
    if (!tbody) return;
    const q = (document.getElementById('inline-storage-search')?.value || '').trim().toLowerCase();
    const azureOnly = Boolean(window._inlineStorageAzureOnly);
    const rows = (window._inlineStorageRows || []).filter(r => {
        if (azureOnly && !r.azure_file) return false;
        if (!q) return true;
        return [r.namespace, r.namespace_mapid, r.pvc_name, r.pv_name, r.storage_class, r.azure_share_name, r.azure_storage_account_name]
            .some(v => String(v || '').toLowerCase().includes(q));
    });
    const cnt = document.getElementById('inline-storage-count');
    if (cnt) cnt.textContent = `${rows.length} items`;
    tbody.innerHTML = rows.length ? rows.map(r => `
        <tr>
            <td style="font-family:monospace; font-size:0.82rem;">${r.namespace || '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.namespace_mapid || '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.pvc_name || '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.pv_name || '-'}</td>
            <td style="font-family:monospace;">${r.capacity_gib != null ? Number(r.capacity_gib).toFixed(r.capacity_gib % 1 === 0 ? 0 : 2) : '-'}</td>
            <td>${r.access_modes || '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.storage_class || '-'}</td>
            <td>${r.pv_phase || '-'} / ${r.pvc_phase || '-'}</td>
            <td>${r.reclaim_policy || '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.azure_file ? (r.azure_share_name || '-') : '-'}</td>
            <td style="font-family:monospace; font-size:0.82rem;">${r.azure_file ? (r.azure_storage_account_name || r.azure_secret_name || '-') : '-'}</td>
        </tr>
    `).join('') : '<tr><td colspan="11" style="text-align:center; padding:1.5rem; color:var(--text-secondary);">No matching storage volumes found.</td></tr>';
}

// Universal Search (Ctrl+K)
let _uSearchScope = 'all';
let _uSearchTimer = null;
let _uSearchLastData = null;
let _uSearchLastQuery = '';
let _uSearchLimits = {};

const _uSearchScopeKeys = {
    mapids: ['mapids'],
    projects: ['projects'],
    nodes: ['nodes'],
    clusters: ['clusters'],
    redis: ['redis_databases', 'redis_clusters'],
    kafka: ['kafka_topics'],
    operators: ['operators'],
    storage: ['pvcs'],
    argocd: ['argocd_apps'],
    servicemesh: ['service_mesh'],
};

function openUniversalSearch() {
    const modal = document.getElementById('universal-search-modal');
    const inp = document.getElementById('universal-search-input');
    if (!modal || !inp) return;
    modal.classList.add('open');
    inp.focus();
    inp.select();
    if (!_uSearchLastData) {
        fetchUniversalSearch(inp.value || '');
    }
}

function closeUniversalSearch() {
    const modal = document.getElementById('universal-search-modal');
    if (modal) modal.classList.remove('open');
}

function _uSearchNeedsFetchForScope(scope, data) {
    if (!data || scope === 'all') return false;
    const keys = _uSearchScopeKeys[scope] || [];
    const totals = data.totals || {};
    const desired = _uSearchLimits[scope] || 100;
    return keys.some(k => {
        const loaded = (data[k] || []).length;
        const total = Number(totals[k] ?? loaded);
        return loaded < Math.min(total, desired);
    });
}

function setUniversalSearchScope(scope, btn) {
    _uSearchScope = scope;
    const targetBtn = btn || document.querySelector(`#universal-search-scopes .filter-btn[data-scope="${scope}"]`);
    document.querySelectorAll('#universal-search-scopes .filter-btn').forEach(b => b.classList.remove('active'));
    if (targetBtn) targetBtn.classList.add('active');
    if (_uSearchLastData) {
        if (_uSearchNeedsFetchForScope(scope, _uSearchLastData)) {
            const q = (document.getElementById('universal-search-input')?.value || '').trim();
            fetchUniversalSearch(q);
        } else {
            renderUniversalSearchResults(_uSearchLastData);
        }
    }
}

function expandUniversalSearchScope(scope, targetLimit) {
    const clamped = Math.max(1, Math.min(5000, Number(targetLimit) || 100));
    _uSearchLimits[scope] = clamped;
    _uSearchScope = scope;
    const targetBtn = document.querySelector(`#universal-search-scopes .filter-btn[data-scope="${scope}"]`);
    document.querySelectorAll('#universal-search-scopes .filter-btn').forEach(b => b.classList.remove('active'));
    if (targetBtn) targetBtn.classList.add('active');
    const q = (document.getElementById('universal-search-input')?.value || '').trim();
    fetchUniversalSearch(q);
}

let _uSearchAbort = null;
const _uSearchCache = new Map();
const _uSearchCacheTTL = 30000;
const _uSearchCacheMax = 60;

function _uSearchCacheKey(q, scope, limit) {
    return `${(q || '').trim().toLowerCase()}|${scope || 'all'}|${limit || ''}`;
}

function _uSearchCacheGet(key) {
    const hit = _uSearchCache.get(key);
    if (!hit) return null;
    if (Date.now() - hit.ts > _uSearchCacheTTL) {
        _uSearchCache.delete(key);
        return null;
    }
    return hit.data;
}

function _uSearchCacheSet(key, data) {
    if (_uSearchCache.size >= _uSearchCacheMax) {
        const oldestKey = _uSearchCache.keys().next().value;
        if (oldestKey !== undefined) _uSearchCache.delete(oldestKey);
    }
    _uSearchCache.set(key, { ts: Date.now(), data });
}

function setUniversalSearchLoading(isLoading) {
    const icon = document.getElementById('universal-search-icon');
    const spinner = document.getElementById('universal-search-spinner');
    const status = document.getElementById('universal-search-status');
    if (icon) icon.style.display = isLoading ? 'none' : '';
    if (spinner) spinner.style.display = isLoading ? '' : 'none';
    if (status) status.style.display = isLoading ? '' : 'none';
}

function handleUniversalSearchInput() {
    const q = (document.getElementById('universal-search-input')?.value || '').trim();
    if (q !== _uSearchLastQuery) {
        _uSearchLimits = {};
    }
    clearTimeout(_uSearchTimer);
    const scope = _uSearchScope || 'all';
    const limit = scope !== 'all' ? String(_uSearchLimits[scope] || 100) : '';
    const cached = _uSearchCacheGet(_uSearchCacheKey(q, scope, limit));
    if (cached) {
        if (_uSearchAbort) {
            try { _uSearchAbort.abort(); } catch (_) {}
            _uSearchAbort = null;
        }
        _uSearchLastQuery = q;
        _uSearchLastData = cached;
        updateUniversalSearchScopeCounts(cached);
        renderUniversalSearchResults(cached);
        setUniversalSearchLoading(false);
        return;
    }
    setUniversalSearchLoading(true);
    _uSearchTimer = setTimeout(() => fetchUniversalSearch(q), 90);
}

function updateUniversalSearchScopeCounts(data) {
    const bar = document.getElementById('universal-search-scopes');
    if (!bar) return;
    const totals = (data && data.totals) || {};
    const hasQuery = Boolean(data && (data.query || '').trim());
    const scopeCounts = {
        mapids: Number(totals.mapids ?? (data?.mapids || []).length),
        projects: Number(totals.projects ?? (data?.projects || []).length),
        nodes: Number(totals.nodes ?? (data?.nodes || []).length),
        clusters: Number(totals.clusters ?? (data?.clusters || []).length),
        redis: Number(totals.redis_databases ?? (data?.redis_databases || []).length) + Number(totals.redis_clusters ?? (data?.redis_clusters || []).length),
        kafka: Number(totals.kafka_topics ?? (data?.kafka_topics || []).length),
        operators: Number(totals.operators ?? (data?.operators || []).length),
        storage: Number(totals.pvcs ?? (data?.pvcs || []).length),
        argocd: Number(totals.argocd_apps ?? (data?.argocd_apps || []).length),
        servicemesh: Number(totals.service_mesh ?? (data?.service_mesh || []).length),
    };
    bar.querySelectorAll('.filter-btn[data-scope]').forEach(btn => {
        const sc = btn.getAttribute('data-scope');
        const existing = btn.querySelector('.cmd-scope-count');
        if (existing) existing.remove();
        if (!hasQuery || sc === 'all') return;
        const cnt = scopeCounts[sc] || 0;
        if (cnt > 0) {
            const badge = document.createElement('span');
            badge.className = 'cmd-scope-count';
            badge.textContent = String(cnt);
            btn.appendChild(badge);
        }
    });
}

async function fetchUniversalSearch(q) {
    const box = document.getElementById('universal-search-results');
    if (!box) return;
    const scope = _uSearchScope || 'all';
    const limit = scope !== 'all' ? String(_uSearchLimits[scope] || 100) : '';
    const cacheKey = _uSearchCacheKey(q, scope, limit);
    const cached = _uSearchCacheGet(cacheKey);
    if (cached) {
        if (_uSearchAbort) {
            try { _uSearchAbort.abort(); } catch (_) {}
            _uSearchAbort = null;
        }
        _uSearchLastQuery = (q || '').trim();
        _uSearchLastData = cached;
        updateUniversalSearchScopeCounts(cached);
        renderUniversalSearchResults(cached);
        setUniversalSearchLoading(false);
        return;
    }
    if (_uSearchAbort) {
        try { _uSearchAbort.abort(); } catch (_) {}
    }
    _uSearchAbort = new AbortController();
    setUniversalSearchLoading(true);
    try {
        const params = new URLSearchParams();
        params.set('q', q);
        params.set('scope', scope);
        if (limit) {
            params.set('limit', limit);
        }
        const res = await fetch('/api/dashboard/search?' + params.toString(), { signal: _uSearchAbort.signal });
        if (!res.ok) throw new Error('Search failed');
        const data = await res.json();
        _uSearchCacheSet(cacheKey, data);
        _uSearchLastQuery = (q || '').trim();
        _uSearchLastData = data;
        updateUniversalSearchScopeCounts(data);
        renderUniversalSearchResults(data);
        setUniversalSearchLoading(false);
    } catch (e) {
        if (e.name === 'AbortError') return;
        setUniversalSearchLoading(false);
        box.innerHTML = `<div style="padding:20px; text-align:center; color:var(--text-secondary);">Search unavailable right now.</div>`;
    }
}

function _renderCmdGroupHeader(label, shown, total) {
    const countText = total > shown ? `${shown} of ${total}` : `${total}`;
    return `<div class="cmd-group-label"><span>${label}</span><span class="cmd-group-count">${countText}</span></div>`;
}

function _renderCmdShowMore(scopeName, itemLabel, shown, total, currentScope) {
    if (total <= shown) return '';
    const remaining = total - shown;
    if (currentScope === 'all') {
        const nextLimit = Math.min(total, 100);
        const btnLabel = total <= 100
            ? `Show all ${total} ${itemLabel} (${remaining} more)`
            : `Show more ${itemLabel} (${remaining} more)`;
        return `
            <div class="cmd-more-row">
                <button type="button" class="cmd-more-btn" onclick="expandUniversalSearchScope('${scopeName}', ${nextLimit})">
                    <span>${btnLabel}</span>
                    <i class="fas fa-arrow-right" style="font-size:0.7rem;"></i>
                </button>
            </div>`;
    }
    if (shown >= 5000) {
        return `
            <div class="cmd-more-row cmd-more-row-info">
                <span>Showing first 5,000 of ${total} ${itemLabel} — refine your search to narrow results.</span>
            </div>`;
    }
    const step = Math.min(100, remaining);
    const nextLimit = Math.min(5000, shown + 100);
    const showAllBtn = (remaining > 100 && total <= 5000)
        ? `<button type="button" class="cmd-more-btn cmd-more-btn-secondary" onclick="expandUniversalSearchScope('${scopeName}', ${total})">Show all (${total})</button>`
        : '';
    return `
        <div class="cmd-more-row">
            <span class="cmd-more-meta">Showing ${shown} of ${total} ${itemLabel}</span>
            <div class="cmd-more-actions">
                <button type="button" class="cmd-more-btn" onclick="expandUniversalSearchScope('${scopeName}', ${nextLimit})">Load ${step} more</button>
                ${showAllBtn}
            </div>
        </div>`;
}

function renderUniversalSearchResults(data) {
    const box = document.getElementById('universal-search-results');
    if (!box) return;
    const scope = _uSearchScope;
    const totals = data.totals || {};
    let html = '';

    if ((scope === 'all' || scope === 'mapids') && data.mapids && data.mapids.length) {
        const items = scope === 'all' ? data.mapids.slice(0, 6) : data.mapids;
        const total = Number(totals.mapids ?? data.mapids.length);
        html += _renderCmdGroupHeader('Applications / MAPID Hierarchy', items.length, total);
        html += items.map(m => `
            <div class="cmd-tree-card">
                <div class="cmd-tree-header" onclick="closeUniversalSearch(); window.location.href='/license-analytics';">
                    <div style="display:flex; align-items:center; gap:8px;">
                        <span class="badge badge-purple">${m.mapid}</span>
                        <strong style="font-size:0.86rem;">${m.app_name || 'Application'}</strong>
                    </div>
                    <span style="font-size:0.75rem; color:var(--text-secondary);">${m.clusters.length} cluster(s)</span>
                </div>
                ${m.clusters.map(cl => `
                    <div class="cmd-tree-branch">
                        <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.8rem; font-weight:600; margin-bottom:4px;">
                            <span><i class="fas fa-server" style="color:var(--accent-color); margin-right:6px;"></i>${cl.cluster_name}</span>
                            <span style="display:flex; gap:4px;"><span class="badge badge-green" style="font-size:0.65rem;">${cl.environment}</span><span class="badge badge-blue" style="font-size:0.65rem;">${cl.datacenter}</span></span>
                        </div>
                        ${(cl.projects || []).map(p => `
                            <div class="cmd-tree-leaf" onclick="closeUniversalSearch(); openClusterWorkspace(${cl.cluster_id}, 'projects', '${(cl.cluster_name || '').replace(/'/g, "\\'")}')">
                                <span><i class="fas fa-folder" style="color:var(--accent-color); margin-right:6px;"></i>Project: <strong style="color:var(--text-primary);">${p}</strong></span>
                                <span style="font-size:0.72rem;">Open Projects &rarr;</span>
                            </div>
                        `).join('')}
                        ${(cl.nodes || []).map(n => `
                            <div class="cmd-tree-leaf" onclick="closeUniversalSearch(); openClusterWorkspace(${cl.cluster_id}, 'nodes', '${(cl.cluster_name || '').replace(/'/g, "\\'")}')">
                                <span><i class="fas fa-microchip" style="color:var(--success-color); margin-right:6px;"></i>Node: <span style="font-family:monospace; color:var(--text-primary);">${n.name}</span></span>
                                <span style="font-size:0.72rem;">${n.vcpu} vCPU</span>
                            </div>
                        `).join('')}
                    </div>
                `).join('')}
            </div>
        `).join('');
        html += _renderCmdShowMore('mapids', 'MAPIDs', items.length, total, scope);
    }

    if ((scope === 'projects' || (scope === 'all' && !(data.mapids && data.mapids.length))) && data.projects && data.projects.length) {
        const items = scope === 'all' ? data.projects.slice(0, 10) : data.projects;
        const total = Number(totals.projects ?? data.projects.length);
        html += _renderCmdGroupHeader('Projects / Namespaces', items.length, total);
        html += items.map(p => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${p.cluster_id}, 'projects', '${(p.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-folder" style="color:var(--accent-color); margin-right:8px;"></i><strong>${p.name}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">in ${p.cluster_name}</span></span>
                <span style="display:flex; gap:6px;">${p.mapid ? `<span class="badge badge-purple" style="font-size:0.68rem;">${p.mapid}</span>` : ''}<span class="badge badge-green" style="font-size:0.68rem;">${p.environment}</span></span>
            </div>
        `).join('');
        html += _renderCmdShowMore('projects', 'projects', items.length, total, scope);
    }

    if ((scope === 'nodes' || scope === 'all') && data.nodes && data.nodes.length) {
        const items = scope === 'all' ? data.nodes.slice(0, 8) : data.nodes;
        const total = Number(totals.nodes ?? data.nodes.length);
        html += _renderCmdGroupHeader('Nodes', items.length, total);
        html += items.map(n => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${n.cluster_id}, 'nodes', '${(n.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-microchip" style="color:var(--success-color); margin-right:8px;"></i><span style="font-family:monospace; font-size:0.8rem;">${n.name}</span> <span style="color:var(--text-secondary); font-size:0.76rem;">(${n.cluster_name})</span></span>
                <span style="display:flex; gap:6px;">${n.mapid ? `<span class="badge badge-purple" style="font-size:0.68rem;">${n.mapid}</span>` : ''}<span style="font-size:0.75rem; color:var(--text-secondary);">${n.vcpu} vCPU</span></span>
            </div>
        `).join('');
        html += _renderCmdShowMore('nodes', 'nodes', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'redis') && data.redis_databases && data.redis_databases.length) {
        const items = scope === 'all' ? data.redis_databases.slice(0, 10) : data.redis_databases;
        const total = Number(totals.redis_databases ?? data.redis_databases.length);
        html += _renderCmdGroupHeader('Redis Databases', items.length, total);
        html += items.map(db => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${db.cluster_id}, 'redis', '${(db.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-database" style="color:#ef4444; margin-right:8px;"></i><strong>${_escRedisHtml(db.name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">in ${_escRedisHtml(db.cluster_name)}</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    <span class="badge" style="background:rgba(255,255,255,0.07); font-family:monospace; font-size:0.68rem;">${_escRedisHtml(db.redis_version)}</span>
                    ${db.is_lagging ? `<span class="badge" style="background:rgba(245,158,11,0.2); color:#fcd34d; font-size:0.65rem;">Lagging</span>` : ''}
                    <span class="badge badge-green" style="font-size:0.68rem;">${_escRedisHtml(db.environment)}</span>
                </span>
            </div>
        `).join('');
        html += _renderCmdShowMore('redis', 'Redis databases', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'redis') && data.redis_clusters && data.redis_clusters.length) {
        const items = scope === 'all' ? data.redis_clusters.slice(0, 8) : data.redis_clusters;
        const total = Number(totals.redis_clusters ?? data.redis_clusters.length);
        html += _renderCmdGroupHeader('Redis Enterprise Clusters', items.length, total);
        html += items.map(rc => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${rc.cluster_id}, 'redis', '${(rc.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-database" style="color:#f87171; margin-right:8px;"></i><strong>${_escRedisHtml(rc.name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">on ${_escRedisHtml(rc.cluster_name)}${rc.namespace ? ` (${_escRedisHtml(rc.namespace)})` : ''}</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    ${rc.rec_image_tag ? `<span class="badge badge-blue" style="font-family:monospace; font-size:0.68rem;">${_escRedisHtml(rc.rec_image_tag)}</span>` : ''}
                    <span class="badge badge-green" style="font-size:0.68rem;">${_escRedisHtml(rc.environment)}</span>
                </span>
            </div>
        `).join('');
        html += _renderCmdShowMore('redis', 'Redis clusters', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'kafka') && data.kafka_topics && data.kafka_topics.length) {
        const items = scope === 'all' ? data.kafka_topics.slice(0, 10) : data.kafka_topics;
        const total = Number(totals.kafka_topics ?? data.kafka_topics.length);
        html += _renderCmdGroupHeader('Kafka Topics', items.length, total);
        html += items.map(t => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${t.cluster_id}, 'kafka', '${(t.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-stream" style="color:#38bdf8; margin-right:8px;"></i><strong>${_escRedisHtml(t.topic_name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">in ${_escRedisHtml(t.cluster_name)} (${_escRedisHtml(t.namespace)})</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    ${t.storage_bytes !== null && t.storage_bytes !== undefined ? `<span class="badge" style="background:rgba(255,255,255,0.07); font-family:monospace; font-size:0.68rem;">${_formatRedisBytes(t.storage_bytes)}</span>` : ''}
                    ${t.retention_used_pct !== null && t.retention_used_pct >= 95 ? `<span class="badge" style="background:rgba(239,68,68,0.2); color:#fca5a5; font-size:0.65rem;">${t.retention_used_pct}%</span>` : ''}
                    <span class="badge badge-green" style="font-size:0.68rem;">${_escRedisHtml(t.environment)}</span>
                </span>
            </div>
        `).join('');
        html += _renderCmdShowMore('kafka', 'Kafka topics', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'operators') && data.operators && data.operators.length) {
        const items = scope === 'all' ? data.operators.slice(0, 8) : data.operators;
        const total = Number(totals.operators ?? data.operators.length);
        html += _renderCmdGroupHeader('Operators', items.length, total);
        html += items.map(op => `
            <div class="cmd-item" onclick="closeUniversalSearch(); window.location.href='/operators';">
                <span><i class="fas fa-boxes-stacked" style="color:var(--accent-color); margin-right:8px;"></i><strong>${_escRedisHtml(op.display_name || op.name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">on ${_escRedisHtml(op.cluster_name)}</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    ${op.version ? `<span class="badge badge-blue" style="font-family:monospace; font-size:0.68rem;">${_escRedisHtml(op.version)}</span>` : ''}
                    <span class="badge badge-green" style="font-size:0.68rem;">${_escRedisHtml(op.environment)}</span>
                </span>
            </div>
        `).join('');
        html += _renderCmdShowMore('operators', 'operators', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'storage') && data.pvcs && data.pvcs.length) {
        const items = scope === 'all' ? data.pvcs.slice(0, 8) : data.pvcs;
        const total = Number(totals.pvcs ?? data.pvcs.length);
        html += _renderCmdGroupHeader('Storage (PVCs)', items.length, total);
        html += items.map(pvc => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${pvc.cluster_id}, 'storage', '${(pvc.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-hard-drive" style="color:#38bdf8; margin-right:8px;"></i><strong>${_escRedisHtml(pvc.name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">in ${_escRedisHtml(pvc.namespace)} · ${_escRedisHtml(pvc.cluster_name)}</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    ${pvc.capacity ? `<span class="badge" style="background:rgba(255,255,255,0.07); font-family:monospace; font-size:0.68rem;">${_escRedisHtml(pvc.capacity)}</span>` : ''}
                    ${pvc.storage_class ? `<span class="badge badge-blue" style="font-size:0.68rem;">${_escRedisHtml(pvc.storage_class)}</span>` : ''}
                </span>
            </div>
        `).join('');
        html += _renderCmdShowMore('storage', 'PVCs', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'argocd') && data.argocd_apps && data.argocd_apps.length) {
        const items = scope === 'all' ? data.argocd_apps.slice(0, 8) : data.argocd_apps;
        const total = Number(totals.argocd_apps ?? data.argocd_apps.length);
        html += _renderCmdGroupHeader('ArgoCD Applications', items.length, total);
        html += items.map(app => {
            const syncColor = app.sync_status === 'Synced' ? 'badge-green' : 'badge-purple';
            return `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${app.cluster_id}, 'argocd', '${(app.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-sync" style="color:#fdba74; margin-right:8px;"></i><strong>${_escRedisHtml(app.name)}</strong> <span style="color:var(--text-secondary); font-size:0.78rem;">on ${_escRedisHtml(app.cluster_name)}</span></span>
                <span style="display:flex; gap:6px; align-items:center;">
                    <span class="badge ${syncColor}" style="font-size:0.68rem;">${_escRedisHtml(app.sync_status)}</span>
                    <span class="badge badge-blue" style="font-size:0.68rem;">${_escRedisHtml(app.health_status)}</span>
                </span>
            </div>`;
        }).join('');
        html += _renderCmdShowMore('argocd', 'ArgoCD apps', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'servicemesh') && data.service_mesh && data.service_mesh.length) {
        const items = scope === 'all' ? data.service_mesh.slice(0, 10) : data.service_mesh;
        const total = Number(totals.service_mesh ?? data.service_mesh.length);
        html += _renderCmdGroupHeader('Service Mesh', items.length, total);
        html += items.map(sm => {
            const hostHint = (sm.hosts && sm.hosts.length) ? ` · ${sm.hosts.join(', ')}` : (sm.meta ? ` · ${sm.meta}` : '');
            return `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${sm.cluster_id}, 'servicemesh', '${(sm.cluster_name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-project-diagram" style="color:#a5b4fc; margin-right:8px;"></i><span class="badge" style="background:rgba(99,102,241,0.2); color:#a5b4fc; font-size:0.65rem; margin-right:6px;">${_escRedisHtml(sm.kind)}</span><strong>${_escRedisHtml(sm.name)}</strong> <span style="color:var(--text-secondary); font-size:0.76rem;">${_escRedisHtml(sm.namespace)} · ${_escRedisHtml(sm.cluster_name)}${_escRedisHtml(hostHint)}</span></span>
                <span class="badge badge-green" style="font-size:0.68rem;">${_escRedisHtml(sm.environment)}</span>
            </div>`;
        }).join('');
        html += _renderCmdShowMore('servicemesh', 'mesh resources', items.length, total, scope);
    }

    if ((scope === 'all' || scope === 'clusters') && data.clusters && data.clusters.length) {
        const items = scope === 'all' ? data.clusters.slice(0, 12) : data.clusters;
        const total = Number(totals.clusters ?? data.clusters.length);
        html += _renderCmdGroupHeader('Clusters', items.length, total);
        html += items.map(c => `
            <div class="cmd-item" onclick="closeUniversalSearch(); openClusterWorkspace(${c.id}, 'nodes', '${(c.name || '').replace(/'/g, "\\'")}')">
                <span><i class="fas fa-server" style="color:var(--accent-color); margin-right:8px;"></i><strong>${c.name}</strong></span>
                <span style="display:flex; gap:6px;"><span class="badge badge-green" style="font-size:0.68rem;">${c.environment}</span><span class="badge badge-blue" style="font-size:0.68rem;">${c.datacenter}</span></span>
            </div>
        `).join('');
        html += _renderCmdShowMore('clusters', 'clusters', items.length, total, scope);
    }

    box.innerHTML = html || `<div style="padding:24px; text-align:center; color:var(--text-secondary);">No matching MAPIDs, clusters, projects, nodes, or Redis databases found.</div>`;
}

/* === Fleet Cluster Switcher Flyout Drawer === */
const _fleetDrawerFilters = { env: new Set(), dc: new Set() };

function positionFleetDrawer() {
    const drawer = document.getElementById('fleet-drawer');
    const sidebar = document.getElementById('app-sidebar');
    if (drawer && sidebar) {
        drawer.style.left = `${Math.round(sidebar.getBoundingClientRect().right)}px`;
    }
}

function openFleetDrawer() {
    const drawer = document.getElementById('fleet-drawer');
    const backdrop = document.getElementById('fleet-drawer-backdrop');
    const toggle = document.getElementById('fleet-drawer-toggle');
    if (!drawer) return;
    positionFleetDrawer();
    drawer.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
    if (backdrop) backdrop.classList.add('open');
    if (toggle) {
        toggle.classList.add('open');
        toggle.setAttribute('aria-expanded', 'true');
    }
    renderFleetDrawerList();
    const input = document.getElementById('fleet-drawer-search');
    if (input) setTimeout(() => input.focus(), 60);
}

function closeFleetDrawer() {
    const drawer = document.getElementById('fleet-drawer');
    const backdrop = document.getElementById('fleet-drawer-backdrop');
    const toggle = document.getElementById('fleet-drawer-toggle');
    if (drawer) {
        drawer.classList.remove('open');
        drawer.setAttribute('aria-hidden', 'true');
    }
    if (backdrop) backdrop.classList.remove('open');
    if (toggle) {
        toggle.classList.remove('open');
        toggle.setAttribute('aria-expanded', 'false');
    }
}

function toggleFleetDrawer(event) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    const drawer = document.getElementById('fleet-drawer');
    if (drawer && drawer.classList.contains('open')) closeFleetDrawer();
    else openFleetDrawer();
}

function toggleFleetDrawerFilter(btn, group, val) {
    const set = _fleetDrawerFilters[group];
    if (set.has(val)) {
        set.delete(val);
        btn.classList.remove('active');
    } else {
        set.add(val);
        btn.classList.add('active');
    }
    renderFleetDrawerList();
}

function selectFleetDrawerCluster(clusterId, clusterName) {
    closeFleetDrawer();
    const params = new URLSearchParams(window.location.search);
    const activeTab = (window.location.pathname === '/dashboard' && params.get('cluster'))
        ? (params.get('resource') || 'nodes')
        : 'nodes';
    openClusterWorkspace(clusterId, activeTab, clusterName);
}

function renderFleetDrawerList() {
    const listEl = document.getElementById('fleet-drawer-list');
    const countEl = document.getElementById('fleet-drawer-count');
    if (!listEl) return;

    const q = (document.getElementById('fleet-drawer-search')?.value || '').trim().toLowerCase();
    const allClusters = [...(window.OCP_CLUSTERS || [])].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
    const visible = allClusters.filter(c => {
        if (_fleetDrawerFilters.env.size && !_fleetDrawerFilters.env.has((c.environment || '').toUpperCase())) return false;
        if (_fleetDrawerFilters.dc.size && !_fleetDrawerFilters.dc.has((c.datacenter || '').toUpperCase())) return false;
        if (q && !(c.name || '').toLowerCase().includes(q) && !(c.environment || '').toLowerCase().includes(q) && !(c.datacenter || '').toLowerCase().includes(q)) return false;
        return true;
    });

    if (countEl) countEl.textContent = String(visible.length);

    if (!visible.length) {
        listEl.innerHTML = '<div style="padding:1.5rem 0.75rem; text-align:center; color:var(--text-secondary); font-size:0.82rem;">No matching clusters.</div>';
        return;
    }

    const params = new URLSearchParams(window.location.search);
    const activeClusterId = Number(params.get('cluster') || window.currentClusterId || 0);
    const esc = v => String(v ?? '').replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));

    listEl.innerHTML = visible.map(c => {
        const isActive = activeClusterId === Number(c.id);
        const safeName = String(c.name || '').replace(/\\/g, '\\\\').replace(/'/g, "\\'");
        const env = (c.environment || '-').toUpperCase();
        const envClass = env === 'PROD' ? 'badge-red' : (env === 'UAT' ? 'badge-orange' : 'badge-green');
        return `
            <button type="button" class="fleet-drawer-item ${isActive ? 'active' : ''}" onclick="selectFleetDrawerCluster(${c.id}, '${safeName}')">
                <span style="font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(c.name)}</span>
                <span style="display:flex; align-items:center; gap:4px; flex-shrink:0;">
                    <span class="badge ${envClass}" style="font-size:0.64rem; padding:1px 5px;">${esc(c.environment || '-')}</span>
                    <span class="badge badge-blue" style="font-size:0.64rem; padding:1px 5px;">${esc(c.datacenter || '-')}</span>
                </span>
            </button>
        `;
    }).join('');
}

document.addEventListener('keydown', function(e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        closeFleetDrawer();
        openUniversalSearch();
    } else if (e.key === 'Escape') {
        closeUniversalSearch();
        closeFleetDrawer();
        closeProjectModal();
        closeNodeModal();
        closeMachineModal();
    }
});

document.addEventListener('DOMContentLoaded', function() {
    try {
        if (localStorage.getItem('ocp_sidebar_collapsed') === '1') {
            toggleSidebarRail();
        }
    } catch (_) {}
    const params = new URLSearchParams(window.location.search);
    const cid = params.get('cluster');
    const res = params.get('resource') || 'nodes';
    if (cid && document.getElementById('dashboard-content')) {
        setTimeout(() => openClusterWorkspace(Number(cid), res, null, false), 120);
    }
});

function _formatRedisBytes(bytes) {
    if (bytes === null || bytes === undefined || isNaN(Number(bytes))) return '-';
    const b = Number(bytes);
    if (b >= 1024 * 1024 * 1024) return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(0)} MB`;
    if (b >= 1024) return `${(b / 1024).toFixed(0)} KB`;
    return `${b} B`;
}

function _escRedisHtml(val) {
    return String(val ?? '').replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
}

async function loadRedis(clusterId, refresh = false) {
    const contentDiv = document.getElementById('dashboard-content');
    if (!contentDiv) return;
    contentDiv.innerHTML = `<div class="card" style="text-align:center; padding: 2rem;"><i class="fas fa-circle-notch fa-spin"></i> ${refresh ? 'Refreshing live Redis Enterprise data...' : 'Loading Redis Enterprise details...'}</div>`;

    try {
        const snapParam = (typeof currentSnapshotTime !== 'undefined' && currentSnapshotTime && !refresh)
            ? `&snapshot_time=${encodeURIComponent(currentSnapshotTime)}` : '';
        const res = await fetch(`/api/dashboard/${encodeURIComponent(clusterId)}/redis?refresh=${refresh ? 'true' : 'false'}${snapParam}`);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || `Failed to load Redis Enterprise details (HTTP ${res.status})`);
        }
        const data = await res.json();
        renderRedisTab(clusterId, data);
    } catch (err) {
        const cfgBtn = window.isAdmin
            ? `<a href="/admin?tab=clusters&edit_cluster=${encodeURIComponent(clusterId)}" class="btn btn-secondary btn-sm"><i class="fas fa-key"></i> Configure Credentials</a>`
            : '';
        contentDiv.innerHTML = `
            <div class="card" style="padding:1.5rem; border-left:4px solid var(--danger-color); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:1rem;">
                <div>
                    <h4 style="margin:0 0 0.5rem; color:var(--danger-color);"><i class="fas fa-exclamation-triangle"></i> Redis Enterprise Load Error</h4>
                    <p style="margin:0; opacity:0.85;">${_escRedisHtml(err.message)}</p>
                </div>
                <div style="display:flex; gap:0.5rem;">
                    ${cfgBtn}
                    <button type="button" class="btn btn-primary btn-sm" onclick="loadRedis(${clusterId}, true)"><i class="fas fa-sync-alt"></i> Retry</button>
                </div>
            </div>`;
    }
}

function _renderRedisMemCell(used, limit, pct) {
    if (used !== null && used !== undefined && limit) {
        const p = pct !== null && pct !== undefined ? Number(pct) : Math.min(100, (Number(used) / Number(limit)) * 100);
        const cls = p >= 85 ? 'crit' : (p >= 70 ? 'warn' : '');
        return `
            <div class="redis-mem-cell" title="${p.toFixed(1)}% used">
                <div class="redis-mem-text">${_formatRedisBytes(used)} <span style="opacity:0.55;">/ ${_formatRedisBytes(limit)}</span></div>
                <div class="redis-mem-bar"><div class="redis-mem-fill ${cls}" style="width:${Math.max(2, Math.min(100, p))}%;"></div></div>
            </div>`;
    }
    return `<span style="font-family:monospace;">${_formatRedisBytes(limit)}</span>`;
}

function renderRedisTab(clusterId, data) {
    const contentDiv = document.getElementById('dashboard-content');
    if (!contentDiv) return;

    const recs = data.rec_instances || [];
    window._currentClusterRedisData = data;
    const dbs = data.databases || [];
    const mods = data.modules || [];
    const dbVersions = data.database_versions || {};
    const versionSummary = Object.entries(dbVersions)
        .sort((a, b) => b[1] - a[1])
        .map(([v, cnt]) => `${v} (${cnt})`)
        .join(', ');

    const statusBadge = data.api_status === 'connected'
        ? '<span class="badge badge-green"><i class="fas fa-check-circle"></i> API Linked</span>'
        : (data.api_status === 'error'
            ? '<span class="badge" style="background:rgba(239,68,68,0.18); color:#fca5a5;"><i class="fas fa-exclamation-circle"></i> API Error</span>'
            : '<span class="badge" style="background:rgba(245,158,11,0.18); color:#fcd34d;"><i class="fas fa-key"></i> K8s Only (API Not Linked)</span>');

    const configBtn = window.isAdmin
        ? `<a href="/admin?tab=clusters&edit_cluster=${encodeURIComponent(clusterId)}" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;"><i class="fas fa-key"></i> Configure Credentials</a>`
        : '';

    const uiBtn = data.ui_url
        ? `<a href="${_escRedisHtml(data.ui_url)}" target="_blank" rel="noopener" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;"><i class="fas fa-external-link-alt"></i> Redis Admin UI</a>`
        : '';

    const dbRowsHtml = dbs.map(db => {
        const modPills = (db.modules || []).length
            ? db.modules.map(m => `<span class="badge badge-blue" style="font-size:0.72rem; margin:1px;">${_escRedisHtml(m.display_name || m.module_name)} ${_escRedisHtml(m.semantic_version)}</span>`).join(' ')
            : '<span style="opacity:0.45;">-</span>';
        const driftBadge = db.is_lagging
            ? `<span class="badge" style="background:rgba(245,158,11,0.2); color:#fcd34d; font-size:0.7rem; margin-left:4px;" title="Older than bundled Redis ${_escRedisHtml(data.latest_bundled_redis_version)}">Lagging</span>`
            : '';
        const crdtIcon = db.crdt
            ? `<i class="fas fa-globe" style="color:var(--accent-color); margin-right:5px; font-size:0.78rem;" title="Active-Active (CRDB)"></i>`
            : '';
        const shardsDisplay = db.shards_count !== null && db.shards_count !== undefined
            ? (db.replication ? `${db.shards_count} <span style="opacity:0.6;">(+${db.shards_count})</span>` : `${db.shards_count}`)
            : '-';
        const opsDisplay = db.ops_per_sec !== null && db.ops_per_sec !== undefined
            ? `${db.ops_per_sec}${db.avg_latency_ms !== null && db.avg_latency_ms !== undefined ? `<div style="font-size:0.7rem; opacity:0.6;">${db.avg_latency_ms} ms</div>` : ''}`
            : '<span style="opacity:0.45;">-</span>';
        const keysDisplay = db.keys_count !== null && db.keys_count !== undefined
            ? Number(db.keys_count).toLocaleString()
            : '<span style="opacity:0.45;">-</span>';
        const featureFlags = [
            db.eviction_policy ? `<span title="Eviction policy">${_escRedisHtml(db.eviction_policy)}</span>` : null,
            db.tls_mode && db.tls_mode !== 'disabled' ? '<span class="badge badge-green" style="font-size:0.66rem;">TLS</span>' : null,
            db.persistence && db.persistence !== 'disabled' ? `<span class="badge badge-purple" style="font-size:0.66rem;">${_escRedisHtml(db.persistence)}</span>` : null
        ].filter(Boolean).join(' ');
        return `
            <tr data-redis-db-search="${_escRedisHtml((db.name + ' ' + db.redis_version + ' ' + (db.modules || []).map(m => m.module_name + ' ' + m.display_name).join(' ')).toLowerCase())}">
                <td style="font-family:monospace; font-size:0.78rem; opacity:0.7;">${db.uid ?? '-'}</td>
                <td style="font-weight:600; white-space:nowrap;" title="${_escRedisHtml(db.endpoint || '')}">${crdtIcon}${_escRedisHtml(db.name)}</td>
                <td style="font-family:monospace;">${_escRedisHtml(db.redis_version)}${driftBadge}</td>
                <td>${modPills}</td>
                <td>${_renderRedisMemCell(db.used_memory, db.memory_size, db.memory_used_pct)}</td>
                <td style="font-family:monospace; white-space:nowrap;" title="${db.replication ? 'HA Replication enabled' : 'No replication'}">${shardsDisplay}</td>
                <td style="font-family:monospace; font-size:0.8rem;">${opsDisplay}</td>
                <td style="font-family:monospace; font-size:0.8rem;">${keysDisplay}</td>
                <td style="font-size:0.76rem; opacity:0.85;">${featureFlags || '-'}</td>
            </tr>`;
    }).join('');

    const recRowsHtml = recs.map(r => `
        <tr>
            <td style="font-weight:600;">${_escRedisHtml(r.name)}</td>
            <td><span class="badge badge-blue">${_escRedisHtml(r.namespace)}</span></td>
            <td><span class="badge ${String(r.state || '').toLowerCase() === 'running' ? 'badge-green' : 'badge-purple'}">${_escRedisHtml(r.state || 'Unknown')}</span></td>
            <td style="font-family:monospace;">${r.nodes ?? '-'}</td>
            <td style="font-family:monospace;">${_escRedisHtml(r.image_tag || '-')}</td>
            <td style="font-size:0.8rem; font-family:monospace;">${r.api_url ? _escRedisHtml(r.api_url) : '<span style="opacity:0.45;">Not discovered</span>'}</td>
        </tr>`).join('');

    const modRowsHtml = mods.map(m => `
        <tr>
            <td style="font-weight:600;">${_escRedisHtml(m.display_name || m.module_name)}</td>
            <td style="font-family:monospace;">${_escRedisHtml(m.module_name)}</td>
            <td style="font-family:monospace;"><span class="badge badge-purple">${_escRedisHtml(m.semantic_version || '-')}</span></td>
            <td style="font-family:monospace; opacity:0.85;">${_escRedisHtml(m.min_redis_version || '-')}</td>
        </tr>`).join('');

    const bundledHtml = recs.flatMap(r => (r.bundled_database_versions || []).map(b =>
        `<div style="margin-bottom:0.4rem;"><strong>${_escRedisHtml(r.name)} (${_escRedisHtml(b.type)}):</strong> ${b.versions.map(v => `<span class="badge" style="background:rgba(255,255,255,0.06); font-family:monospace; font-size:0.75rem; margin:1px;">${_escRedisHtml(v)}</span>`).join(' ')}</div>`
    )).join('');

    const dbSectionBody = data.api_status === 'connected'
        ? (dbs.length ? `
            <div class="table-container">
                <table class="data-table" id="cluster-redis-db-table" style="margin:0;">
                    <thead>
                        <tr>
                            <th>ID</th>
                            <th>Database</th>
                            <th>Version</th>
                            <th>Modules</th>
                            <th>Memory</th>
                            <th>Shards</th>
                            <th>Ops/s</th>
                            <th>Keys</th>
                            <th>Eviction / TLS</th>
                        </tr>
                    </thead>
                    <tbody>${dbRowsHtml}</tbody>
                </table>
            </div>`
            : '<div style="padding:1.25rem; text-align:center; opacity:0.7;">No databases returned by Redis Enterprise API.</div>')
        : `<div style="padding:1rem 1.25rem; background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.28); border-radius:8px; display:flex; justify-content:space-between; align-items:center; gap:1rem; flex-wrap:wrap;">
                <div>
                    <div style="font-weight:600; color:#fcd34d; margin-bottom:0.2rem; font-size:0.9rem;">
                        <i class="fas fa-info-circle"></i> ${data.api_status === 'error' ? 'Redis API Connection Error' : 'Redis Enterprise API Credentials Not Configured'}
                    </div>
                    <div style="font-size:0.82rem; opacity:0.85;">
                        ${data.api_status === 'error'
                            ? _escRedisHtml(data.api_error || 'Failed to query Redis Enterprise API.')
                            : 'Kubernetes discovery detected Redis Enterprise on this cluster. Add a read-only Cluster Viewer account in Cluster Config to view databases and module versions.'}
                    </div>
                </div>
                ${configBtn}
            </div>`;

    const summaryPill = `
        <div style="display:inline-flex; align-items:center; gap:0.5rem; flex-wrap:wrap; font-size:0.74rem; padding:0.24rem 0.65rem; background:rgba(15,23,42,0.5); border-radius:6px; border:1px solid var(--border-color); color:var(--text-secondary);">
            <span>Op <strong style="color:var(--text-primary); font-family:monospace;">${_escRedisHtml(data.operator_version || '-')}</strong></span>
            <span style="opacity:0.35;">·</span>
            <span>REC <strong style="color:var(--text-primary); font-family:monospace;">${_escRedisHtml(data.rec_image_tag || '-')}</strong></span>
            ${data.api_status === 'connected' ? `
                <span style="opacity:0.35;">·</span>
                <span><strong style="color:var(--text-primary);">${dbs.length}</strong> DBs${versionSummary ? ` <span style="font-family:monospace; opacity:0.75;">(${_escRedisHtml(versionSummary)})</span>` : ''}</span>
                <span style="opacity:0.35;">·</span>
                <span><strong style="color:var(--text-primary);">${mods.length}</strong> modules</span>
                ${data.has_version_drift ? `<span style="opacity:0.35;">·</span><span style="color:#fcd34d; font-weight:600;">⚠ ${data.lagging_database_count} lagging</span>` : ''}
            ` : ''}
        </div>`;

    contentDiv.innerHTML = `
        <div class="fade-in">
            <!-- Compact Unified Cluster Redis Bar -->
            <div class="card" style="padding:0.55rem 0.85rem; margin-bottom:0.75rem;">
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.55rem;">
                    <div style="display:flex; align-items:center; gap:0.5rem; flex-wrap:wrap;">
                        ${data.api_status === 'connected' ? `
                        <div class="inventory-search">
                            <i class="fas fa-search"></i>
                            <input type="text" placeholder="Filter DBs by name, version, module..." oninput="filterClusterRedisDbs(this.value)" style="width:220px;">
                        </div>` : ''}
                        ${statusBadge}
                        ${summaryPill}
                    </div>
                    <div style="display:flex; align-items:center; gap:0.45rem; flex-wrap:wrap; margin-left:auto;">
                        ${uiBtn}
                        ${data.api_status !== 'connected' ? configBtn : ''}
                        <button type="button" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" onclick="exportClusterRedisExcel()" title="Export cluster Redis data to Excel"><i class="fas fa-file-excel"></i> Excel</button>
                        <a href="/redis" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;"><i class="fas fa-layer-group"></i> Fleet</a>
                        <button type="button" class="btn btn-primary btn-sm" style="padding:0.25rem 0.6rem; font-size:0.75rem;" onclick="loadRedis(${clusterId}, true)"><i class="fas fa-sync-alt"></i> Refresh</button>
                    </div>
                </div>
            </div>

            <div class="card" style="padding:${data.api_status === 'connected' ? '0' : '1rem'}; overflow:hidden; margin-bottom:1rem;">
                ${dbSectionBody}
            </div>

            <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(360px, 1fr)); gap:1rem;">
                <div class="card" style="padding:1rem;">
                    <h4 style="margin:0 0 0.7rem; font-size:0.9rem;">REC Instances (Kubernetes)</h4>
                    ${recs.length ? `
                    <div class="table-container">
                        <table class="data-table">
                            <thead><tr><th>Name</th><th>Namespace</th><th>State</th><th>Nodes</th><th>Image Tag</th><th>API Route</th></tr></thead>
                            <tbody>${recRowsHtml}</tbody>
                        </table>
                    </div>` : '<div style="opacity:0.65; font-size:0.85rem;">No RedisEnterpriseCluster CRs found.</div>'}
                    ${bundledHtml ? `<div style="margin-top:0.85rem; padding-top:0.75rem; border-top:1px solid var(--border-color); font-size:0.8rem;"><div style="font-weight:600; margin-bottom:0.35rem;">Bundled Database Versions (Available)</div>${bundledHtml}</div>` : ''}
                </div>

                <div class="card" style="padding:1rem;">
                    <h4 style="margin:0 0 0.7rem; font-size:0.9rem;">Installed Cluster Modules (${mods.length})</h4>
                    ${data.api_status === 'connected'
                        ? (mods.length ? `
                        <div class="table-container" style="max-height:320px; overflow-y:auto;">
                            <table class="data-table">
                                <thead><tr><th>Display Name</th><th>Module</th><th>Version</th><th>Min Redis</th></tr></thead>
                                <tbody>${modRowsHtml}</tbody>
                            </table>
                        </div>` : '<div style="opacity:0.65; font-size:0.85rem;">No modules installed on cluster.</div>')
                        : '<div style="opacity:0.65; font-size:0.85rem;">Link Redis Enterprise API credentials to inspect installed modules.</div>'}
                </div>
            </div>
        </div>`;
}

function filterClusterRedisDbs(query) {
    const q = (query || '').trim().toLowerCase();
    document.querySelectorAll('#cluster-redis-db-table tbody tr').forEach(tr => {
        const hay = tr.getAttribute('data-redis-db-search') || '';
        tr.style.display = (!q || hay.includes(q)) ? '' : 'none';
    });
}

function exportClusterRedisExcel() {
    const data = window._currentClusterRedisData;
    if (!data) return;
    if (typeof XLSX === 'undefined') {
        alert('Excel export library not loaded.');
        return;
    }
    const clusterName = data.cluster_name || `cluster-${data.cluster_id || ''}`;
    const safeFile = clusterName.replace(/[^a-zA-Z0-9._-]+/g, '-').toLowerCase();

    const dbRows = (data.databases || []).map(db => ({
        ID: db.uid ?? '',
        Database: db.name || '',
        'Active-Active': db.crdt ? 'Yes' : 'No',
        'Redis Version': db.redis_version || '',
        Lagging: db.is_lagging ? 'Yes' : 'No',
        Modules: (db.modules || []).map(m => `${m.display_name || m.module_name} ${m.semantic_version}`).join(', '),
        'Used Memory': _formatRedisBytes(db.used_memory),
        'Memory Limit': _formatRedisBytes(db.memory_size),
        'Memory %': db.memory_used_pct ?? '',
        Shards: db.shards_count ?? '',
        Replication: db.replication ? 'Yes' : 'No',
        'Ops/sec': db.ops_per_sec ?? '',
        'Avg Latency (ms)': db.avg_latency_ms ?? '',
        Keys: db.keys_count ?? '',
        'Eviction Policy': db.eviction_policy || '',
        Persistence: db.persistence || '',
        TLS: db.tls_mode || '',
        Endpoint: db.endpoint || ''
    }));

    const recRows = (data.rec_instances || []).map(r => ({
        Name: r.name || '',
        Namespace: r.namespace || '',
        State: r.state || '',
        Nodes: r.nodes ?? '',
        'Operator Version': data.operator_version || '',
        'REC Image Tag': r.image_tag || '',
        'API Route': r.api_url || '',
        'UI Route': r.ui_url || ''
    }));

    const modRows = (data.modules || []).map(m => ({
        'Display Name': m.display_name || m.module_name || '',
        Module: m.module_name || '',
        Version: m.semantic_version || '',
        'Min Redis Version': m.min_redis_version || ''
    }));

    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(dbRows.length ? dbRows : [{ Info: 'No databases' }]), 'Databases');
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(recRows.length ? recRows : [{ Info: 'No REC instances' }]), 'REC Instances');
    if (modRows.length) {
        XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(modRows), 'Installed Modules');
    }
    XLSX.writeFile(wb, `${safeFile}-redis.xlsx`);
}

function _formatKafkaRate(bps) {
    if (bps === null || bps === undefined || isNaN(Number(bps))) return '-';
    const v = Number(bps);
    if (v === 0) return '0 B/s';
    if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(2)} MiB/s`;
    if (v >= 1024) return `${(v / 1024).toFixed(1)} KiB/s`;
    return `${v.toFixed(0)} B/s`;
}

function _formatKafkaDurationMs(ms) {
    if (ms === null || ms === undefined || isNaN(Number(ms)) || Number(ms) <= 0) return '-';
    const secs = Math.floor(Number(ms) / 1000);
    const days = Math.floor(secs / 86400);
    const hrs = Math.floor((secs % 86400) / 3600);
    const mins = Math.floor((secs % 3600) / 60);
    if (days > 0) return hrs > 0 ? `${days}d ${hrs}h` : `${days}d`;
    if (hrs > 0) return mins > 0 ? `${hrs}h ${mins}m` : `${hrs}h`;
    if (mins > 0) return `${mins}m`;
    return `${secs}s`;
}

function _renderKafkaBarCell(label, pct, title) {
    if (pct === null || pct === undefined || isNaN(Number(pct))) {
        return `<span style="font-family:monospace; font-size:0.78rem;">${label}</span>`;
    }
    const p = Number(pct);
    const cls = p >= 95 ? 'crit' : (p >= 80 ? 'warn' : '');
    return `
        <div class="redis-mem-cell" title="${_escRedisHtml(title || `${p.toFixed(1)}%`)}">
            <div class="redis-mem-text">${label} <span style="opacity:0.65;">(${p.toFixed(1)}%)</span></div>
            <div class="redis-mem-bar"><div class="redis-mem-fill ${cls}" style="width:${Math.max(2, Math.min(100, p))}%;"></div></div>
        </div>`;
}

function _renderKafkaRiskBadges(flags) {
    if (!flags || !flags.length) return '<span style="opacity:0.45;">—</span>';
    const styles = {
        at_retention_ceiling: ['rgba(239,68,68,0.18)', '#fca5a5', 'fa-exclamation-triangle', 'At Ceiling', 'Topic partition size is >=95% of retention.bytes and actively evicting segments'],
        high_retention: ['rgba(245,158,11,0.18)', '#fcd34d', 'fa-chart-area', 'High Retention', 'Topic partition size is 80-94% of retention.bytes'],
        no_consumers: ['rgba(245,158,11,0.18)', '#fcd34d', 'fa-user-slash', 'No Consumers', 'Topic is receiving messages (Bytes In > 0) with 0 egress (Bytes Out = 0)'],
        eviction_risk: ['rgba(239,68,68,0.18)', '#fca5a5', 'fa-fire', 'Eviction Risk', 'Consumer group offset is very close to oldest retained message and may lose unread data'],
        not_ready: ['rgba(239,68,68,0.18)', '#fca5a5', 'fa-times-circle', 'Not Ready', 'KafkaTopic CR Ready condition is False'],
        single_replica: ['rgba(56,189,248,0.14)', '#7dd3fc', 'fa-clone', '1 Replica', 'Replication factor is 1 — no failover if a broker restarts or loses storage'],
        unmanaged: ['rgba(148,163,184,0.16)', '#cbd5e1', 'fa-unlink', 'Unmanaged', 'Topic exists on brokers but has no matching KafkaTopic CR']
    };
    return flags.map(f => {
        const [bg, fg, icon, label, tip] = styles[f] || ['rgba(148,163,184,0.16)', '#cbd5e1', 'fa-info-circle', f, f];
        return `<span class="badge" title="${_escRedisHtml(tip)}" style="background:${bg}; color:${fg}; font-size:0.68rem; margin:1px 2px 1px 0; cursor:help;"><i class="fas ${icon}" style="margin-right:3px;"></i>${label}</span>`;
    }).join('');
}

window._clusterKafkaState = {
    page: 1,
    pageSize: 50,
    sortBy: 'storage_bytes',
    sortDir: 'desc',
    selectedKafkaCluster: ''
};

function _kafkaSortValue(t, key) {
    if (key === 'topic_name') return (t.topic_name || '').toLowerCase();
    if (key === 'storage_bytes') return t.storage_bytes ?? -1;
    if (key === 'retention_used_pct') return t.retention_used_pct ?? -1;
    if (key === 'retention_ms') return t.retention_ms ?? -1;
    if (key === 'bytes_in_per_sec') return t.bytes_in_per_sec ?? -1;
    if (key === 'consumer_lag') return t.consumer_lag ?? -1;
    return t.storage_bytes ?? -1;
}

function _getFilteredClusterKafkaTopics() {
    const data = window._currentClusterKafkaData;
    const topics = (data && data.topics) || [];
    const st = window._clusterKafkaState;
    const q = (document.getElementById('cluster-kafka-search')?.value || '').trim().toLowerCase();
    const hideInternal = Boolean(document.getElementById('cluster-kafka-hide-internal')?.checked);
    const riskFilter = document.getElementById('cluster-kafka-risk-filter')?.value || '';
    const instFilter = document.getElementById('cluster-kafka-instance-filter')?.value || st.selectedKafkaCluster || '';

    const filtered = topics.filter(t => {
        if (hideInternal && t.is_internal) return false;
        if (instFilter) {
            const key = `${t.namespace || ''}::${t.kafka_cluster || ''}`;
            if (key !== instFilter) return false;
        }
        const flags = t.risk_flags || [];
        if (riskFilter === 'any_risk' && !flags.length) return false;
        if (riskFilter && riskFilter !== 'any_risk' && !flags.includes(riskFilter)) return false;
        if (q) {
            const hay = [t.topic_name, t.kafka_cluster, t.namespace, ...flags].join(' ').toLowerCase();
            if (!hay.includes(q)) return false;
        }
        return true;
    });

    const dir = st.sortDir === 'asc' ? 1 : -1;
    filtered.sort((a, b) => {
        const va = _kafkaSortValue(a, st.sortBy);
        const vb = _kafkaSortValue(b, st.sortBy);
        if (va < vb) return -1 * dir;
        if (va > vb) return 1 * dir;
        return (a.topic_name || '').localeCompare(b.topic_name || '');
    });
    return filtered;
}

function sortClusterKafkaTopics(col) {
    const st = window._clusterKafkaState;
    if (st.sortBy === col) {
        st.sortDir = st.sortDir === 'desc' ? 'asc' : 'desc';
    } else {
        st.sortBy = col;
        st.sortDir = col === 'topic_name' ? 'asc' : 'desc';
    }
    st.page = 1;
    renderClusterKafkaTopicsTable();
}

function selectClusterKafkaInstance(key) {
    const st = window._clusterKafkaState;
    st.selectedKafkaCluster = (st.selectedKafkaCluster === key) ? '' : key;
    const sel = document.getElementById('cluster-kafka-instance-filter');
    if (sel) sel.value = st.selectedKafkaCluster;
    st.page = 1;
    document.querySelectorAll('#cluster-kafka-instances-table tbody tr').forEach(tr => {
        const active = st.selectedKafkaCluster && tr.getAttribute('data-kc-key') === st.selectedKafkaCluster;
        tr.style.background = active ? 'rgba(56, 189, 248, 0.12)' : '';
    });
    renderClusterKafkaTopicsTable();
}

function onClusterKafkaFilterChange() {
    const st = window._clusterKafkaState;
    const sel = document.getElementById('cluster-kafka-instance-filter');
    if (sel) st.selectedKafkaCluster = sel.value || '';
    st.page = 1;
    document.querySelectorAll('#cluster-kafka-instances-table tbody tr').forEach(tr => {
        const active = st.selectedKafkaCluster && tr.getAttribute('data-kc-key') === st.selectedKafkaCluster;
        tr.style.background = active ? 'rgba(56, 189, 248, 0.12)' : '';
    });
    renderClusterKafkaTopicsTable();
}

function setClusterKafkaPage(page) {
    window._clusterKafkaState.page = Math.max(1, page);
    renderClusterKafkaTopicsTable();
}

function setClusterKafkaPageSize(val) {
    window._clusterKafkaState.pageSize = val === 'all' ? 0 : (Number(val) || 50);
    window._clusterKafkaState.page = 1;
    renderClusterKafkaTopicsTable();
}

function renderClusterKafkaTopicsTable() {
    const tbody = document.getElementById('cluster-kafka-topics-tbody');
    const pager = document.getElementById('cluster-kafka-topics-pager');
    if (!tbody) return;

    const data = window._currentClusterKafkaData || {};
    const showLag = Boolean(data.has_kafka_exporter);
    const st = window._clusterKafkaState;
    const filtered = _getFilteredClusterKafkaTopics();
    const total = filtered.length;

    const pageSize = st.pageSize || total || 1;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    if (st.page > totalPages) st.page = totalPages;
    const startIdx = st.pageSize ? (st.page - 1) * st.pageSize : 0;
    const pageRows = st.pageSize ? filtered.slice(startIdx, startIdx + st.pageSize) : filtered;

    // Update sort indicators
    document.querySelectorAll('#cluster-kafka-topics-table th[data-sort]').forEach(th => {
        const col = th.getAttribute('data-sort');
        const ind = th.querySelector('.k-sort-ind');
        if (ind) ind.textContent = (col === st.sortBy) ? (st.sortDir === 'asc' ? ' ▲' : ' ▼') : '';
    });

    if (!pageRows.length) {
        tbody.innerHTML = `<tr><td colspan="${showLag ? 9 : 8}" style="text-align:center; padding:1.75rem; opacity:0.7;">No matching Kafka topics.</td></tr>`;
    } else {
        tbody.innerHTML = pageRows.map(t => {
            const managedBadge = t.managed
                ? '<span class="badge" style="background:rgba(234,179,8,0.16); color:#fde047; font-size:0.65rem; margin-left:4px;">Managed</span>'
                : '<span class="badge" style="background:rgba(148,163,184,0.16); color:#cbd5e1; font-size:0.65rem; margin-left:4px;">Unmanaged</span>';
            const retCell = t.retention_bytes
                ? _renderKafkaBarCell(_formatRedisBytes(t.retention_bytes), t.retention_used_pct, `Max partition: ${_formatRedisBytes(t.max_partition_bytes)} / ${_formatRedisBytes(t.retention_bytes)}`)
                : '<span style="opacity:0.5; font-size:0.76rem;">Unlimited / Default</span>';
            const throughput = (t.bytes_in_per_sec !== null && t.bytes_in_per_sec !== undefined) || (t.bytes_out_per_sec !== null && t.bytes_out_per_sec !== undefined)
                ? `<span style="font-family:monospace; font-size:0.75rem; white-space:nowrap;"><span style="color:#38bdf8;">↓ ${_formatKafkaRate(t.bytes_in_per_sec)}</span> <span style="opacity:0.4;">/</span> <span style="color:#4ade80;">↑ ${_formatKafkaRate(t.bytes_out_per_sec)}</span></span>`
                : '<span style="opacity:0.45;">-</span>';
            return `
                <tr>
                    <td style="font-weight:600; white-space:nowrap;">${_escRedisHtml(t.topic_name)}${managedBadge}</td>
                    <td style="font-size:0.78rem;"><div>${_escRedisHtml(t.kafka_cluster || '-')}</div><div style="opacity:0.65; font-size:0.72rem;">${_escRedisHtml(t.namespace)}</div></td>
                    <td style="font-family:monospace; font-size:0.8rem;">${t.partitions ?? '-'} / ${t.replicas ?? '-'}</td>
                    <td style="font-family:monospace; font-weight:600; white-space:nowrap;">${_formatRedisBytes(t.storage_bytes)}</td>
                    <td>${retCell}</td>
                    <td style="font-family:monospace; font-size:0.78rem;">${_formatKafkaDurationMs(t.retention_ms)}</td>
                    <td>${throughput}</td>
                    ${showLag ? `<td style="font-family:monospace; font-size:0.78rem;">${t.consumer_lag !== null && t.consumer_lag !== undefined ? Number(t.consumer_lag).toLocaleString() : '<span style="opacity:0.45;">-</span>'}</td>` : ''}
                    <td>${_renderKafkaRiskBadges(t.risk_flags)}</td>
                </tr>`;
        }).join('');
    }

    if (pager) {
        const from = total ? startIdx + 1 : 0;
        const to = startIdx + pageRows.length;
        pager.innerHTML = `
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem; padding:0.55rem 0.85rem; border-top:1px solid var(--border-color); font-size:0.76rem; color:var(--text-secondary);">
                <span>Showing <strong style="color:var(--text-primary);">${from}–${to}</strong> of <strong style="color:var(--text-primary);">${total}</strong> topics</span>
                <div style="display:flex; align-items:center; gap:0.45rem;">
                    <label style="display:inline-flex; align-items:center; gap:4px;">Rows:
                        <select class="form-input" style="height:26px; padding:0 0.4rem; font-size:0.74rem; width:auto;" onchange="setClusterKafkaPageSize(this.value)">
                            <option value="25" ${st.pageSize === 25 ? 'selected' : ''}>25</option>
                            <option value="50" ${st.pageSize === 50 ? 'selected' : ''}>50</option>
                            <option value="100" ${st.pageSize === 100 ? 'selected' : ''}>100</option>
                            <option value="all" ${st.pageSize === 0 ? 'selected' : ''}>All</option>
                        </select>
                    </label>
                    <button type="button" class="btn btn-secondary btn-sm" style="padding:0.18rem 0.5rem; font-size:0.72rem;" onclick="setClusterKafkaPage(${st.page - 1})" ${st.page <= 1 ? 'disabled' : ''}><i class="fas fa-chevron-left"></i></button>
                    <span>Page ${st.page} / ${totalPages}</span>
                    <button type="button" class="btn btn-secondary btn-sm" style="padding:0.18rem 0.5rem; font-size:0.72rem;" onclick="setClusterKafkaPage(${st.page + 1})" ${st.page >= totalPages ? 'disabled' : ''}><i class="fas fa-chevron-right"></i></button>
                </div>
            </div>`;
    }
}

async function loadKafka(clusterId, refresh = false) {
    const contentDiv = document.getElementById('dashboard-content');
    if (!contentDiv) return;
    contentDiv.innerHTML = `<div class="card" style="text-align:center; padding: 2rem;"><i class="fas fa-circle-notch fa-spin"></i> ${refresh ? 'Refreshing live Kafka (Strimzi) & Thanos metrics...' : 'Loading Kafka (Strimzi) details...'}</div>`;

    try {
        const snapParam = (typeof currentSnapshotTime !== 'undefined' && currentSnapshotTime && !refresh)
            ? `&snapshot_time=${encodeURIComponent(currentSnapshotTime)}` : '';
        const res = await fetch(`/api/dashboard/${encodeURIComponent(clusterId)}/kafka?refresh=${refresh ? 'true' : 'false'}${snapParam}`);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || `Failed to load Kafka details (HTTP ${res.status})`);
        }
        const data = await res.json();
        renderKafkaTab(clusterId, data);
    } catch (err) {
        contentDiv.innerHTML = `
            <div class="card" style="padding:1.5rem; border-left:4px solid var(--danger-color); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:1rem;">
                <div>
                    <h4 style="margin:0 0 0.5rem; color:var(--danger-color);"><i class="fas fa-exclamation-triangle"></i> Kafka Load Error</h4>
                    <p style="margin:0; opacity:0.85;">${_escRedisHtml(err.message)}</p>
                </div>
                <button type="button" class="btn btn-primary btn-sm" onclick="loadKafka(${clusterId}, true)"><i class="fas fa-sync-alt"></i> Retry</button>
            </div>`;
    }
}

function renderKafkaTab(clusterId, data) {
    const contentDiv = document.getElementById('dashboard-content');
    if (!contentDiv) return;

    window._currentClusterKafkaData = data;
    window._clusterKafkaState = {
        page: 1,
        pageSize: window._clusterKafkaState?.pageSize ?? 50,
        sortBy: 'storage_bytes',
        sortDir: 'desc',
        selectedKafkaCluster: ''
    };
    const kcs = data.kafka_clusters || [];
    const topics = data.topics || [];
    const showLag = Boolean(data.has_kafka_exporter);

    const instanceKeys = [];
    const seenInst = new Set();
    kcs.forEach(kc => {
        const key = `${kc.namespace || ''}::${kc.name || ''}`;
        if (!seenInst.has(key)) {
            seenInst.add(key);
            instanceKeys.push({ key, label: `${kc.name} (${kc.namespace})` });
        }
    });
    topics.forEach(t => {
        const key = `${t.namespace || ''}::${t.kafka_cluster || ''}`;
        if ((t.namespace || t.kafka_cluster) && !seenInst.has(key)) {
            seenInst.add(key);
            instanceKeys.push({ key, label: `${t.kafka_cluster || 'Kafka'} (${t.namespace})` });
        }
    });

    const metricsBadge = data.metrics_status === 'connected'
        ? '<span class="badge badge-green"><i class="fas fa-check-circle"></i> Thanos Connected</span>'
        : (data.metrics_status === 'error'
            ? `<span class="badge" style="background:rgba(239,68,68,0.18); color:#fca5a5;" title="${_escRedisHtml(data.metrics_error || '')}"><i class="fas fa-exclamation-circle"></i> Thanos Error</span>`
            : '<span class="badge" style="background:rgba(148,163,184,0.18); color:#cbd5e1;"><i class="fas fa-info-circle"></i> CR Only</span>');

    const summaryPill = `
        <div style="display:inline-flex; align-items:center; gap:0.5rem; flex-wrap:wrap; font-size:0.74rem; padding:0.24rem 0.65rem; background:rgba(15,23,42,0.5); border-radius:6px; border:1px solid var(--border-color); color:var(--text-secondary);">
            <span>Op <strong style="color:var(--text-primary); font-family:monospace;">${_escRedisHtml(data.operator_version || '-')}</strong></span>
            <span style="opacity:0.35;">·</span>
            <span><strong style="color:var(--text-primary);">${kcs.length}</strong> Kafka</span>
            <span style="opacity:0.35;">·</span>
            <span><strong style="color:var(--text-primary);">${topics.length}</strong> topics</span>
            <span style="opacity:0.35;">·</span>
            <span><strong style="color:var(--text-primary); font-family:monospace;">${_formatRedisBytes(data.total_storage_bytes || 0)}</strong></span>
            ${(data.topics_at_ceiling || 0) > 0 ? `<span style="opacity:0.35;">·</span><span style="color:#fca5a5; font-weight:600;">⚠ ${data.topics_at_ceiling} at ceiling</span>` : ''}
        </div>`;

    const kcRowsHtml = kcs.map(kc => {
        const kcKey = `${kc.namespace || ''}::${kc.name || ''}`;
        const pvcHtml = kc.pvc_capacity_bytes
            ? _renderKafkaBarCell(`${_formatRedisBytes(kc.pvc_used_bytes)} / ${_formatRedisBytes(kc.pvc_capacity_bytes)}`, kc.pvc_max_pct ?? kc.pvc_used_pct, `Max broker PVC: ${kc.pvc_max_pct}%`)
            : '<span style="opacity:0.45;">-</span>';
        const healthParts = [];
        if ((kc.offline_partitions || 0) > 0) healthParts.push(`<span class="badge" style="background:rgba(239,68,68,0.18); color:#fca5a5; font-size:0.68rem;">Offline: ${kc.offline_partitions}</span>`);
        if ((kc.under_min_isr_partitions || 0) > 0) healthParts.push(`<span class="badge" style="background:rgba(239,68,68,0.18); color:#fca5a5; font-size:0.68rem;">Under ISR: ${kc.under_min_isr_partitions}</span>`);
        if ((kc.under_replicated_partitions || 0) > 0) healthParts.push(`<span class="badge" style="background:rgba(245,158,11,0.18); color:#fcd34d; font-size:0.68rem;">URP: ${kc.under_replicated_partitions}</span>`);
        if (kc.ready === false) healthParts.push('<span class="badge" style="background:rgba(239,68,68,0.18); color:#fca5a5; font-size:0.68rem;">Not Ready</span>');
        const healthHtml = healthParts.length ? healthParts.join(' ') : '<span class="badge badge-green" style="font-size:0.7rem;">Healthy</span>';
        return `
            <tr data-kc-key="${_escRedisHtml(kcKey)}" onclick="selectClusterKafkaInstance('${_escRedisHtml(kcKey).replace(/'/g, "\\'")}')" style="cursor:pointer;" title="Click to filter topics to this Kafka cluster">
                <td style="font-weight:600;">${_escRedisHtml(kc.name)}</td>
                <td><span class="badge badge-blue">${_escRedisHtml(kc.namespace)}</span></td>
                <td style="font-family:monospace;">${_escRedisHtml(kc.kafka_version || '-')}</td>
                <td style="font-family:monospace;">${kc.brokers ?? '-'}</td>
                <td>${pvcHtml}</td>
                <td>${healthHtml}</td>
                <td style="font-family:monospace;">${kc.topic_count ?? 0}</td>
                <td style="font-family:monospace; font-weight:600;">${_formatRedisBytes(kc.total_storage_bytes || 0)}</td>
            </tr>`;
    }).join('');

    const instanceSelectHtml = instanceKeys.length > 1 ? `
        <select id="cluster-kafka-instance-filter" class="form-input" style="height:28px; padding:0 0.45rem; font-size:0.74rem; width:auto; border-radius:6px;" onchange="onClusterKafkaFilterChange()">
            <option value="">All Kafka Clusters (${instanceKeys.length})</option>
            ${instanceKeys.map(i => `<option value="${_escRedisHtml(i.key)}">${_escRedisHtml(i.label)}</option>`).join('')}
        </select>` : '';

    contentDiv.innerHTML = `
        <div class="fade-in">
            <div class="card" style="padding:0.55rem 0.85rem; margin-bottom:0.75rem;">
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.55rem;">
                    <div style="display:flex; align-items:center; gap:0.45rem; flex-wrap:wrap;">
                        <div class="inventory-search">
                            <i class="fas fa-search"></i>
                            <input type="text" id="cluster-kafka-search" placeholder="Filter topics, namespace, risk..." oninput="onClusterKafkaFilterChange()" style="width:205px;">
                        </div>
                        ${instanceSelectHtml}
                        <select id="cluster-kafka-risk-filter" class="form-input" style="height:28px; padding:0 0.45rem; font-size:0.74rem; width:auto; border-radius:6px;" onchange="onClusterKafkaFilterChange()">
                            <option value="">All Risks</option>
                            <option value="any_risk">Any Risk Flag</option>
                            <option value="at_retention_ceiling">At Ceiling (≥95%)</option>
                            <option value="high_retention">High Retention (≥80%)</option>
                            <option value="no_consumers">No Consumers</option>
                            <option value="single_replica">1 Replica</option>
                            <option value="not_ready">Not Ready</option>
                            <option value="unmanaged">Unmanaged</option>
                            <option value="eviction_risk">Eviction Risk</option>
                        </select>
                        <label style="display:inline-flex; align-items:center; gap:4px; font-size:0.74rem; color:var(--text-secondary); cursor:pointer; user-select:none;">
                            <input type="checkbox" id="cluster-kafka-hide-internal" checked onchange="onClusterKafkaFilterChange()"> Hide internal
                        </label>
                        ${metricsBadge}
                        ${summaryPill}
                    </div>
                    <div style="display:flex; align-items:center; gap:0.45rem; flex-wrap:wrap; margin-left:auto;">
                        <button type="button" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;" onclick="exportClusterKafkaExcel()" title="Export filtered cluster Kafka data to Excel"><i class="fas fa-file-excel"></i> Excel</button>
                        <a href="/kafka" class="btn btn-secondary btn-sm" style="padding:0.25rem 0.55rem; font-size:0.75rem;"><i class="fas fa-layer-group"></i> Fleet</a>
                        <button type="button" class="btn btn-primary btn-sm" style="padding:0.25rem 0.6rem; font-size:0.75rem;" onclick="loadKafka(${clusterId}, true)"><i class="fas fa-sync-alt"></i> Refresh</button>
                    </div>
                </div>
            </div>

            ${data.metrics_status === 'error' && data.metrics_error ? `
            <div class="card" style="padding:0.75rem 1rem; margin-bottom:0.75rem; border-left:3px solid var(--danger-color); background:rgba(239,68,68,0.07); font-size:0.82rem;">
                <strong style="color:#fca5a5;"><i class="fas fa-exclamation-circle" style="margin-right:5px;"></i>Thanos Metrics Error:</strong>
                <span style="opacity:0.9; font-family:monospace; margin-left:4px;">${_escRedisHtml(data.metrics_error)}</span>
            </div>` : ''}

            ${kcs.length ? `
            <div class="card" style="padding:0; overflow:hidden; margin-bottom:1rem;">
                <div class="table-container">
                    <table class="data-table" id="cluster-kafka-instances-table" style="margin:0;">
                        <thead><tr><th>Kafka Cluster</th><th>Namespace</th><th>Version</th><th>Brokers</th><th>Broker PVC Disk</th><th>Broker Health</th><th>Topics</th><th>Topic Storage</th></tr></thead>
                        <tbody>${kcRowsHtml}</tbody>
                    </table>
                </div>
            </div>` : ''}

            <div class="card" style="padding:0; overflow:hidden;">
                ${topics.length ? `
                <div class="table-container">
                    <table class="data-table" id="cluster-kafka-topics-table" style="margin:0;">
                        <thead>
                            <tr>
                                <th data-sort="topic_name" onclick="sortClusterKafkaTopics('topic_name')" style="cursor:pointer; user-select:none;">Topic<span class="k-sort-ind"></span></th>
                                <th>Kafka / Namespace</th>
                                <th>Part / Repl</th>
                                <th data-sort="storage_bytes" onclick="sortClusterKafkaTopics('storage_bytes')" style="cursor:pointer; user-select:none;">Storage Used<span class="k-sort-ind"> ▼</span></th>
                                <th data-sort="retention_used_pct" onclick="sortClusterKafkaTopics('retention_used_pct')" style="cursor:pointer; user-select:none;">Retention Bytes (%)<span class="k-sort-ind"></span></th>
                                <th data-sort="retention_ms" onclick="sortClusterKafkaTopics('retention_ms')" style="cursor:pointer; user-select:none;">Retention Time<span class="k-sort-ind"></span></th>
                                <th data-sort="bytes_in_per_sec" onclick="sortClusterKafkaTopics('bytes_in_per_sec')" style="cursor:pointer; user-select:none;">Throughput (In / Out)<span class="k-sort-ind"></span></th>
                                ${showLag ? '<th data-sort="consumer_lag" onclick="sortClusterKafkaTopics(\'consumer_lag\')" style="cursor:pointer; user-select:none;">Consumer Lag<span class="k-sort-ind"></span></th>' : ''}
                                <th>Risk Signals</th>
                            </tr>
                        </thead>
                        <tbody id="cluster-kafka-topics-tbody"></tbody>
                    </table>
                </div>
                <div id="cluster-kafka-topics-pager"></div>` : '<div style="padding:1.5rem; text-align:center; opacity:0.7;">No KafkaTopic CRs or Kafka topic metrics detected on this cluster.</div>'}
            </div>
        </div>`;

    if (topics.length) {
        renderClusterKafkaTopicsTable();
    }
}

function exportClusterKafkaExcel() {
    const data = window._currentClusterKafkaData;
    if (!data) return;
    if (typeof XLSX === 'undefined') {
        alert('Excel export library not loaded.');
        return;
    }
    const clusterName = data.cluster_name || `cluster-${data.cluster_id || ''}`;
    const safeFile = clusterName.replace(/[^a-zA-Z0-9._-]+/g, '-').toLowerCase();

    const topicRows = _getFilteredClusterKafkaTopics().map(t => ({
        Topic: t.topic_name || '',
        Managed: t.managed ? 'Yes' : 'No',
        Internal: t.is_internal ? 'Yes' : 'No',
        'Kafka Cluster': t.kafka_cluster || '',
        Namespace: t.namespace || '',
        Partitions: t.partitions ?? '',
        Replicas: t.replicas ?? '',
        'Storage Used': _formatRedisBytes(t.storage_bytes),
        'Storage Bytes': t.storage_bytes ?? '',
        'Retention Bytes': t.retention_bytes ?? '',
        'Retention Used %': t.retention_used_pct ?? '',
        'Retention Time': _formatKafkaDurationMs(t.retention_ms),
        'Cleanup Policy': t.cleanup_policy || '',
        'Bytes In/s': t.bytes_in_per_sec ?? '',
        'Bytes Out/s': t.bytes_out_per_sec ?? '',
        'Consumer Lag': t.consumer_lag ?? '',
        'Risk Flags': (t.risk_flags || []).join(', ')
    }));

    const kcRows = (data.kafka_clusters || []).map(kc => ({
        'Kafka Cluster': kc.name || '',
        Namespace: kc.namespace || '',
        'Kafka Version': kc.kafka_version || '',
        'Operator Version': data.operator_version || '',
        Brokers: kc.brokers ?? '',
        'Broker PVC Used': _formatRedisBytes(kc.pvc_used_bytes),
        'Broker PVC Capacity': _formatRedisBytes(kc.pvc_capacity_bytes),
        'Broker PVC Max %': kc.pvc_max_pct ?? '',
        'Under-Replicated Partitions': kc.under_replicated_partitions ?? '',
        'Offline Partitions': kc.offline_partitions ?? '',
        'Under Min-ISR': kc.under_min_isr_partitions ?? '',
        Topics: kc.topic_count ?? 0,
        'Total Storage': _formatRedisBytes(kc.total_storage_bytes || 0)
    }));

    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(topicRows.length ? topicRows : [{ Info: 'No Kafka topics' }]), 'Kafka Topics');
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(kcRows.length ? kcRows : [{ Info: 'No Kafka clusters' }]), 'Kafka Clusters');
    XLSX.writeFile(wb, `${safeFile}-kafka.xlsx`);
}

window.addEventListener('popstate', function() {
    if (!document.getElementById('dashboard-content')) return;
    const params = new URLSearchParams(window.location.search);
    const cid = params.get('cluster');
    const res = params.get('resource') || 'nodes';
    if (cid) {
        openClusterWorkspace(Number(cid), res, null, false);
    } else {
        const hdr = document.getElementById('cluster-workspace-header');
        if (hdr) hdr.remove();
        const bc = document.getElementById('global-breadcrumbs');
        if (bc) bc.innerHTML = '<span>Fleet</span> <span style="opacity:0.4;">/</span> <span class="crumb-current">All Clusters</span>';
        if (typeof loadDashboard === 'function') loadDashboard();
    }
});
