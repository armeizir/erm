
    function renderRiskPredictionCharts() {
        if (typeof Chart === 'undefined') {
            return;
        }

        const distributionCanvas = document.getElementById('riskPredictionDistributionChart');
        if (distributionCanvas) {
            const labels = {{ risk_prediction_detail.distribution_labels_json|default:"[]"|safe }};
            const values = {{ risk_prediction_detail.distribution_values_json|default:"[]"|safe }};
            const targetLine = {{ risk_prediction_detail.distribution_target_json|default:"[]"|safe }};
            if (labels.length && values.length) {
                new Chart(distributionCanvas, {
                    type: 'line',
                    data: {
                        labels,
                        datasets: [
                            {
                                label: 'Simulated Total',
                                data: values,
                                borderWidth: 2,
                                pointRadius: 0,
                                tension: 0.15
                            },
                            {
                                label: 'Target RKAP',
                                data: targetLine,
                                borderWidth: 2,
                                borderDash: [8, 4],
                                pointRadius: 0
                            }
                        ]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { position: 'bottom' }
                        },
                        scales: {
                            x: { title: { display: true, text: 'Simulasi ke-' } },
                            y: { title: { display: true, text: 'Total Forecast' } }
                        }
                    }
                });
            }
        }

        const multiMetricCanvas = document.getElementById('riskPredictionMultiMetricChart');
        if (multiMetricCanvas) {
            const labels = {{ risk_prediction_detail.multi_metric_labels_json|default:"[]"|safe }};
            const meanValues = {{ risk_prediction_detail.multi_metric_mean_json|default:"[]"|safe }};
            const p20Values = {{ risk_prediction_detail.multi_metric_p20_json|default:"[]"|safe }};
            const p40Values = {{ risk_prediction_detail.multi_metric_p40_json|default:"[]"|safe }};
            const p60Values = {{ risk_prediction_detail.multi_metric_p60_json|default:"[]"|safe }};
            const p80Values = {{ risk_prediction_detail.multi_metric_p80_json|default:"[]"|safe }};
            if (labels.length) {
                new Chart(multiMetricCanvas, {
                    type: 'line',
                    data: {
                        labels,
                        datasets: [
                            { label: 'P80', data: p80Values, borderWidth: 2, borderDash: [6, 4], tension: 0.25 },
                            { label: 'P60', data: p60Values, borderWidth: 2, borderDash: [4, 4], tension: 0.25 },
                            { label: 'Mean Score', data: meanValues, borderWidth: 3, tension: 0.25 },
                            { label: 'P40', data: p40Values, borderWidth: 2, borderDash: [4, 4], tension: 0.25 },
                            { label: 'P20', data: p20Values, borderWidth: 2, borderDash: [6, 4], tension: 0.25 }
                        ]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        interaction: {
                            mode: 'index',
                            intersect: false
                        },
                        plugins: {
                            legend: { position: 'bottom' }
                        },
                        scales: {
                            y: { title: { display: true, text: 'Composite Risk Score' } }
                        }
                    }
                });
            }
        }
    }

    renderRiskPredictionCharts();

    const buttons = document.querySelectorAll('.cell-button');
    const detailBody = document.getElementById('detail-body');
    const detailSubtitle = document.getElementById('detail-subtitle');

    const esc = (v) => { const d = document.createElement('div'); d.textContent = String(v ?? ''); return d.innerHTML; };
    const safeColor = (v) => /^#[0-9a-fA-F]{3,8}$/.test(v || '') ? v : '#e5e7eb';

    function renderCell(button) {
        if (!button || !detailBody || !detailSubtitle) {
            return;
        }

        buttons.forEach((btn) => btn.classList.remove('active'));
        button.classList.add('active');

        const impact = button.dataset.impact || '-';
        const likelihood = button.dataset.likelihood || '-';
        const level = button.dataset.level || '-';
        const score = button.dataset.score || '-';
        const count = parseInt(button.dataset.count || '0', 10);

        let risks = [];
        try {
            risks = JSON.parse(button.dataset.risks || '[]');
        } catch (error) {
            risks = [];
        }

        detailSubtitle.textContent = `Dampak ${impact} × Kemungkinan ${likelihood} · ${level} · Skor ${score}`;

        if (!count || !risks.length) {
            detailBody.innerHTML = '<div class="empty-state">Belum ada risiko pada sel ini.</div>';
            return;
        }

        detailBody.innerHTML = risks.map((risk) => `
            <div class="risk-item">
                <div class="risk-header">
                    <strong>Risk #${esc(risk.no_risiko || '-')} — ${esc(risk.peristiwa_risiko || '-')}</strong>
                    <span class="risk-badge" style="background:${safeColor(risk.color)};">
                        ${esc(risk.level || '-')} · ${esc(risk.score || '-')}
                    </span>
                </div>
                <div class="muted">${esc(risk.summary || '-')}</div>
                <div class="risk-meta">
                    <div><strong>Kategori:</strong> ${esc(risk.kategori_risiko || '-')}</div>
                    <div><strong>Pemilik:</strong> ${esc(risk.pemilik_risiko || '-')}</div>
                    <div><strong>Status:</strong> ${esc(risk.status || '-')}</div>
                    <div><strong>Matriks:</strong> Dampak ${esc(impact)} / Kemungkinan ${esc(likelihood)}</div>
                </div>
            </div>
        `).join('');
    }

    document.querySelectorAll('.filters select').forEach((select) => {
        select.addEventListener('change', () => {
            if (select.form) {
                select.form.submit();
            }
        });
    });

    if (buttons.length > 0) {
        const defaultButton = document.querySelector('.cell-button.active') || buttons[0];
        renderCell(defaultButton);

        buttons.forEach((button) => {
            button.addEventListener('click', () => renderCell(button));
        });
    } else if (detailBody) {
        detailBody.innerHTML = '<div class="empty-state">Belum ada data risiko yang bisa dipetakan ke heatmap.</div>';
    }
