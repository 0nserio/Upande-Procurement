(function () {
    if (window.supplierRfqStatusTimer) clearInterval(window.supplierRfqStatusTimer);
    function update() {
        document.querySelectorAll('[data-rfq-deadline]').forEach(element => {
            const row = element.closest('[data-availability]');
            if (row && row.dataset.availability === 'closed') return;
            const minutes = Math.ceil((Date.parse(element.dataset.rfqDeadline) - Date.now()) / 60000);
            if (!Number.isFinite(minutes)) return;
            if (minutes <= 0) {
                element.textContent = __('Expired');
                if (row) {
                    row.dataset.availability = 'expired';
                    const badge = row.querySelector('.supplier-rfq-badge');
                    const label = row.querySelector('[data-rfq-status-label]');
                    if (badge) badge.dataset.state = 'expired';
                    if (label) label.textContent = __('Expired');
                }
                document.dispatchEvent(new CustomEvent('supplier-rfq-expired'));
            } else {
                const days = Math.floor(minutes / 1440);
                const hours = Math.floor((minutes % 1440) / 60);
                const remainder = minutes % 60;
                element.textContent = days ? `${days}d ${hours}h ${__('left')}` : hours ? `${hours}h ${remainder}m ${__('left')}` : `${remainder}m ${__('left')}`;
            }
        });
    }
    update();
    window.supplierRfqStatusTimer = setInterval(update, 30000);
    if (location.pathname.replace(/\/$/, '') === '/rfq') {
        function refresh() {
            if (sessionStorage.getItem('supplier-rfq-list-refresh')) {
                sessionStorage.removeItem('supplier-rfq-list-refresh');
                location.reload();
            }
        }
        window.addEventListener('pageshow', refresh);
        refresh();
    }
})();
