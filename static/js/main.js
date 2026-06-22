// Auto-close alerts after 4 seconds
document.addEventListener('DOMContentLoaded', () => {
    // Auto-dismiss alerts
    document.querySelectorAll('.alert').forEach(alert => {
        setTimeout(() => {
            alert.style.transition = 'opacity 0.5s';
            alert.style.opacity = '0';
            setTimeout(() => alert.remove(), 500);
        }, 4000);
    });

    // Confirm delete forms
    document.querySelectorAll('form[data-confirm]').forEach(form => {
        form.addEventListener('submit', e => {
            if (!confirm(form.dataset.confirm || 'Are you sure?')) {
                e.preventDefault();
            }
        });
    });

    // Active nav highlighting
    const path = window.location.pathname;
    document.querySelectorAll('.nav-item').forEach(link => {
        const href = link.getAttribute('href');
        if (href && path.startsWith(href) && href !== '/') {
            link.classList.add('active');
        } else if (href === '/dashboard' && path === '/dashboard') {
            link.classList.add('active');
        }
    });

    // Number formatting helper
    window.formatCurrency = (num) => {
        return 'PKR ' + parseFloat(num).toLocaleString('en-PK', {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2
        });
    };

    // Mobile sidebar toggle
    const toggleBtn = document.getElementById('sidebar-toggle');
    const sidebar = document.querySelector('.sidebar');
    if (toggleBtn && sidebar) {
        toggleBtn.addEventListener('click', () => {
            sidebar.classList.toggle('open');
        });
    }

    // Initialize chart if canvas exists
    const deptChart = document.getElementById('deptChart');
    if (deptChart && window.Chart) {
        const labels = JSON.parse(deptChart.dataset.labels || '[]');
        const data = JSON.parse(deptChart.dataset.values || '[]');
        new Chart(deptChart, {
            type: 'doughnut',
            data: {
                labels: labels,
                datasets: [{
                    data: data,
                    backgroundColor: [
                        '#2563eb', '#7c3aed', '#10b981',
                        '#f59e0b', '#06b6d4', '#ef4444'
                    ],
                    borderWidth: 0,
                    hoverOffset: 8
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '70%',
                plugins: {
                    legend: {
                        position: 'right',
                        labels: {
                            color: '#94a3b8',
                            font: { family: 'Inter', size: 12 },
                            padding: 16,
                            usePointStyle: true
                        }
                    }
                }
            }
        });
    }

    const payrollChart = document.getElementById('payrollTrendChart');
    if (payrollChart && window.Chart) {
        const labels = JSON.parse(payrollChart.dataset.labels || '[]');
        const data = JSON.parse(payrollChart.dataset.values || '[]');
        new Chart(payrollChart, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [{
                    label: 'Net Salary (PKR)',
                    data: data,
                    backgroundColor: 'rgba(37, 99, 235, 0.7)',
                    borderRadius: 6,
                    borderSkipped: false
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    x: { grid: { color: 'rgba(99,132,232,0.08)' }, ticks: { color: '#94a3b8' } },
                    y: { grid: { color: 'rgba(99,132,232,0.08)' }, ticks: { color: '#94a3b8' } }
                }
            }
        });
    }
});
