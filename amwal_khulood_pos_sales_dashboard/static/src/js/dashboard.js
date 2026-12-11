/** @odoo-module **/
import { Component, useState, useRef, useExternalListener, onWillStart, onMounted, onPatched, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadJS } from "@web/core/assets";

const MODEL = "amwal.khulood.pos.dashboard";
const CHART_URL = "/amwal_khulood_pos_sales_dashboard/static/lib/chartjs/chart.umd.js";
const PALETTE = ["#b45309", "#0f766e", "#2563eb", "#7c3aed", "#be185d", "#d97706", "#475569", "#15803d", "#0891b2"];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function addDays(iso, n) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

/* ------------------------------------------------------------------ */
class MultiSelect extends Component {
    static template = "amwal_khulood_pos_sales_dashboard.MultiSelect";
    static props = {
        label: String,
        options: Array,
        selected: Array,
        onChange: Function,
    };

    setup() {
        this.state = useState({ open: false });
        this.root = useRef("root");
        useExternalListener(window, "click", (ev) => {
            if (this.root.el && !this.root.el.contains(ev.target)) {
                this.state.open = false;
            }
        });
    }

    get summary() {
        const n = this.props.selected.length;
        if (!n) {
            return "All";
        }
        if (n === 1) {
            const o = this.props.options.find((x) => x.id === this.props.selected[0]);
            return o ? o.name : "1 selected";
        }
        return `${n} selected`;
    }

    isSelected(id) {
        return this.props.selected.includes(id);
    }

    toggle(id) {
        const cur = [...this.props.selected];
        const i = cur.indexOf(id);
        if (i >= 0) {
            cur.splice(i, 1);
        } else {
            cur.push(id);
        }
        this.props.onChange(cur);
    }

    clear() {
        this.props.onChange([]);
    }
}

/* ------------------------------------------------------------------ */
class PosSalesDashboard extends Component {
    static template = "amwal_khulood_pos_sales_dashboard.Dashboard";
    static components = { MultiSelect };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.charts = {};
        this._dirty = false;
        this.weekdays = WEEKDAYS;
        this.peakRef = useRef("peakChart");
        this.branchRef = useRef("branchChart");
        this.dailyRef = useRef("dailyChart");
        this.catRef = useRef("catChart");
        this.payRef = useRef("payChart");
        this.prodRef = useRef("prodChart");
        this.cashRef = useRef("cashChart");

        this.state = useState({
            loading: true,
            error: null,
            options: null,
            data: null,
            preset: "yesterday",
            peakMetric: "sales",
            productMetric: "revenue",
            cashierOptions: [],
            filters: {
                date_from: "",
                date_to: "",
                branch_ids: [],
                config_ids: [],
                cashier_keys: [],
                category_ids: [],
            },
        });

        onWillStart(async () => {
            await loadJS(CHART_URL);
            const options = await this.orm.call(MODEL, "get_options", []);
            this.state.options = options;
            this.state.filters.date_from = options.yesterday;
            this.state.filters.date_to = options.yesterday;
        });
        onMounted(() => this.load());
        onPatched(() => {
            if (this._dirty) {
                this._dirty = false;
                this.renderCharts();
            }
        });
        onWillUnmount(() => {
            Object.values(this.charts).forEach((c) => c && c.destroy());
            this.charts = {};
        });
    }

    /* ---------------- formatting ---------------- */
    fmt(v) {
        const dec = this.state.options ? this.state.options.decimals : 3;
        return Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    }
    fmtInt(v) {
        return Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 0 });
    }
    fmtQty(v) {
        return Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
    }
    hourLabel(h) {
        if (h === null || h === undefined) {
            return "—";
        }
        const hh = h % 12 || 12;
        return `${hh} ${h < 12 ? "AM" : "PM"}`;
    }
    hourRange(h) {
        return h === null || h === undefined ? "—" : `${this.hourLabel(h)} – ${this.hourLabel((h + 1) % 24)}`;
    }

    /* ---------------- filters ---------------- */
    get tillOptions() {
        const sel = this.state.filters.branch_ids;
        return this.state.options.tills.filter((t) => !sel.length || sel.includes(t.branch_id));
    }
    get rangeLabel() {
        const r = this.state.data && this.state.data.range;
        if (!r) {
            return "";
        }
        return r.from === r.to ? r.from : `${r.from} → ${r.to} (${r.days} days)`;
    }
    setFilter(name, values) {
        this.state.filters[name] = values;
        if (name === "branch_ids" && values.length) {
            const allowed = new Set(this.tillOptions.map((t) => t.id));
            this.state.filters.config_ids = this.state.filters.config_ids.filter((id) => allowed.has(id));
        }
    }
    onDateChange() {
        this.state.preset = "custom";
    }
    applyPreset(p) {
        const o = this.state.options;
        const t = o.today;
        const y = o.yesterday;
        let from = y;
        let to = y;
        if (p === "today") {
            from = to = t;
        } else if (p === "last7") {
            from = addDays(y, -6);
        } else if (p === "month") {
            from = t.slice(0, 8) + "01";
            to = t;
        } else if (p === "lastmonth") {
            const first = t.slice(0, 8) + "01";
            to = addDays(first, -1);
            from = to.slice(0, 8) + "01";
        }
        this.state.preset = p;
        this.state.filters.date_from = from;
        this.state.filters.date_to = to;
        this.load();
    }
    resetFilters() {
        Object.assign(this.state.filters, { branch_ids: [], config_ids: [], cashier_keys: [], category_ids: [] });
        this.applyPreset("yesterday");
    }

    /* ---------------- data ---------------- */
    async load() {
        this.state.loading = true;
        this.state.error = null;
        try {
            const f = this.state.filters;
            const data = await this.orm.call(MODEL, "get_dashboard_data", [
                {
                    date_from: f.date_from,
                    date_to: f.date_to,
                    branch_ids: f.branch_ids,
                    config_ids: f.config_ids,
                    cashier_keys: f.cashier_keys,
                    category_ids: f.category_ids,
                },
            ]);
            this._dirty = true;
            this.state.data = data;
            if (!f.cashier_keys.length) {
                this.state.cashierOptions = data.cashier_options;
            }
        } catch (e) {
            this.state.error = (e && e.data && e.data.message) || (e && e.message) || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    /* ---------------- derived ---------------- */
    get kpiCards() {
        const k = this.state.data.kpis;
        const cur = this.state.options.currency;
        return [
            { title: "Sales (ex-VAT)", value: this.fmt(k.sales), sub: cur, color: "#b45309", icon: "fa-money" },
            {
                title: "Refunds",
                value: this.fmt(k.refunds),
                sub: `${this.fmtInt(k.refund_count)} refund orders`,
                color: "#be185d",
                icon: "fa-undo",
            },
            { title: "Net sales", value: this.fmt(k.net), sub: "Sales + refunds", color: "#15803d", icon: "fa-balance-scale" },
            { title: "Orders", value: this.fmtInt(k.orders), sub: "Excl. refund orders", color: "#2563eb", icon: "fa-shopping-basket" },
            { title: "Avg ticket", value: this.fmt(k.avg_ticket), sub: cur + " per order", color: "#7c3aed", icon: "fa-ticket" },
            {
                title: "Peak hour",
                value: this.hourRange(k.peak_hour),
                sub: k.peak_hour === null ? "" : `${this.fmt(k.peak_hour_sales)} · ${this.fmtInt(k.peak_hour_orders)} orders`,
                color: "#d97706",
                icon: "fa-clock-o",
            },
            {
                title: "Top product",
                value: k.top_product ? k.top_product.name : "—",
                sub: k.top_product ? `${this.fmt(k.top_product.revenue)} · ${this.fmtQty(k.top_product.qty)} sold` : "",
                color: "#0f766e",
                icon: "fa-trophy",
                small: true,
            },
            {
                title: "Top branch",
                value: k.top_branch ? k.top_branch.name : "—",
                sub: k.top_branch ? this.fmt(k.top_branch.sales) : "",
                color: "#0891b2",
                icon: "fa-building-o",
                small: true,
            },
        ];
    }
    get isEmpty() {
        const k = this.state.data && this.state.data.kpis;
        return !!k && k.orders === 0 && k.refund_count === 0;
    }
    get heatHours() {
        const d = this.state.data;
        const m = this.state.peakMetric === "orders" ? d.heatmap.orders : d.heatmap.sales;
        const order = [];
        for (let h = 6; h < 24; h++) {
            order.push(h);
        }
        for (let h = 0; h < 6; h++) {
            order.push(h);
        }
        return order.filter((h) => m.some((row) => row[h] > 0));
    }
    heatValue(wd, h) {
        const d = this.state.data.heatmap;
        return (this.state.peakMetric === "orders" ? d.orders : d.sales)[wd][h];
    }
    get heatMax() {
        const d = this.state.data.heatmap;
        const m = this.state.peakMetric === "orders" ? d.orders : d.sales;
        return Math.max(1e-9, ...m.map((row) => Math.max(...row)));
    }
    heatStyle(wd, h) {
        const v = this.heatValue(wd, h);
        if (!v) {
            return "background:#f3f4f6;color:#9ca3af;";
        }
        const a = 0.12 + 0.88 * (v / this.heatMax);
        return `background:rgba(217,119,6,${a.toFixed(3)});color:${a > 0.55 ? "#fff" : "#1f2937"};`;
    }
    heatText(wd, h) {
        const v = this.heatValue(wd, h);
        if (!v) {
            return "";
        }
        return this.state.peakMetric === "orders" ? this.fmtInt(v) : this.fmtInt(Math.round(v));
    }
    heatTitle(wd, h) {
        const d = this.state.data.heatmap;
        return `${WEEKDAYS[wd]} ${this.hourRange(h)}: ${this.fmt(d.sales[wd][h])} · ${this.fmtInt(d.orders[wd][h])} orders`;
    }
    get products() {
        const d = this.state.data;
        return this.state.productMetric === "qty" ? d.products_qty : d.products_revenue;
    }
    setPeakMetric(m) {
        this._dirty = true;
        this.state.peakMetric = m;
    }
    setProductMetric(m) {
        this._dirty = true;
        this.state.productMetric = m;
    }

    /* ---------------- charts ---------------- */
    _draw(key, canvas, config) {
        if (this.charts[key]) {
            this.charts[key].destroy();
            delete this.charts[key];
        }
        if (!canvas || !window.Chart) {
            return;
        }
        this.charts[key] = new window.Chart(canvas, config);
    }

    renderCharts() {
        const d = this.state.data;
        if (!d) {
            return;
        }
        const Chart = window.Chart;
        if (Chart) {
            Chart.defaults.font.family = "inherit";
            Chart.defaults.maintainAspectRatio = false;
        }
        const cur = this.state.options.currency;
        const fmt = (v) => this.fmt(v);

        // peak hour
        const byOrders = this.state.peakMetric === "orders";
        const series = byOrders ? d.hours.orders : d.hours.sales;
        const peak = d.kpis.peak_hour;
        this._draw("peak", this.peakRef.el, {
            type: "bar",
            data: {
                labels: Array.from({ length: 24 }, (_, h) => this.hourLabel(h)),
                datasets: [
                    {
                        data: series,
                        backgroundColor: series.map((_, h) => (h === peak ? "#b45309" : "#f5c58b")),
                        borderRadius: 4,
                    },
                ],
            },
            options: {
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: (items) => this.hourRange(items[0].dataIndex),
                            label: (it) =>
                                `${fmt(d.hours.sales[it.dataIndex])} ${cur} · ${this.fmtInt(d.hours.orders[it.dataIndex])} orders`,
                        },
                    },
                },
                scales: { y: { beginAtZero: true, ticks: { callback: (v) => this.fmtInt(v) } } },
            },
        });

        // branches (stacked per POS till)
        const maxTills = Math.max(1, ...d.branches.map((b) => b.tills.length));
        const branchSets = [];
        for (let i = 0; i < maxTills; i++) {
            branchSets.push({
                label: `POS ${i + 1}`,
                data: d.branches.map((b) => (b.tills[i] ? b.tills[i].sales : 0)),
                backgroundColor: PALETTE[i % PALETTE.length],
                borderRadius: 3,
            });
        }
        this._draw("branch", this.branchRef.el, {
            type: "bar",
            data: { labels: d.branches.map((b) => b.name), datasets: branchSets },
            options: {
                plugins: {
                    tooltip: {
                        callbacks: {
                            label: (it) => {
                                const t = d.branches[it.dataIndex].tills[it.datasetIndex];
                                return t ? `${t.name}: ${fmt(t.sales)} ${cur} · ${t.orders} orders` : "";
                            },
                        },
                    },
                },
                scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true, ticks: { callback: (v) => this.fmtInt(v) } } },
            },
        });

        // daily trend
        this._draw("daily", this.dailyRef.el, {
            type: "bar",
            data: {
                labels: d.daily.map((r) => r.date),
                datasets: [
                    { type: "bar", label: `Sales (${cur})`, data: d.daily.map((r) => r.sales), backgroundColor: "#f5c58b", borderRadius: 3, yAxisID: "y" },
                    { type: "line", label: "Orders", data: d.daily.map((r) => r.orders), borderColor: "#0f766e", backgroundColor: "#0f766e", tension: 0.3, yAxisID: "y1" },
                ],
            },
            options: {
                scales: {
                    y: { beginAtZero: true, ticks: { callback: (v) => this.fmtInt(v) } },
                    y1: { beginAtZero: true, position: "right", grid: { drawOnChartArea: false } },
                },
            },
        });

        // categories (top 8 + others)
        const cats = d.categories.slice(0, 8);
        const rest = d.categories.slice(8).reduce((s, c) => s + c.revenue, 0);
        if (rest > 0) {
            cats.push({ name: "Others", revenue: rest });
        }
        this._draw("cat", this.catRef.el, {
            type: "doughnut",
            data: {
                labels: cats.map((c) => c.name),
                datasets: [{ data: cats.map((c) => c.revenue), backgroundColor: cats.map((_, i) => PALETTE[i % PALETTE.length]) }],
            },
            options: {
                plugins: { legend: { position: "right" }, tooltip: { callbacks: { label: (it) => `${it.label}: ${fmt(it.parsed)} ${cur}` } } },
            },
        });

        // payments
        this._draw("pay", this.payRef.el, {
            type: "doughnut",
            data: {
                labels: d.payments.map((p) => p.name),
                datasets: [{ data: d.payments.map((p) => p.amount), backgroundColor: d.payments.map((_, i) => PALETTE[(i + 3) % PALETTE.length]) }],
            },
            options: {
                plugins: { legend: { position: "right" }, tooltip: { callbacks: { label: (it) => `${it.label}: ${fmt(it.parsed)} ${cur}` } } },
            },
        });

        // top products
        const byQty = this.state.productMetric === "qty";
        const prods = this.products.slice(0, 10);
        this._draw("prod", this.prodRef.el, {
            type: "bar",
            data: {
                labels: prods.map((p) => p.name),
                datasets: [{ data: prods.map((p) => (byQty ? p.qty : p.revenue)), backgroundColor: "#0f766e", borderRadius: 3 }],
            },
            options: {
                indexAxis: "y",
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { label: (it) => `${fmt(prods[it.dataIndex].revenue)} ${cur} · ${this.fmtQty(prods[it.dataIndex].qty)} sold` } },
                },
                scales: { y: { ticks: { autoSkip: false } } },
            },
        });

        // cashiers
        const cash = d.cashiers.slice(0, 10);
        this._draw("cash", this.cashRef.el, {
            type: "bar",
            data: {
                labels: cash.map((c) => c.name),
                datasets: [{ data: cash.map((c) => c.sales), backgroundColor: "#7c3aed", borderRadius: 3 }],
            },
            options: {
                indexAxis: "y",
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { label: (it) => `${fmt(cash[it.dataIndex].sales)} ${cur} · ${cash[it.dataIndex].orders} orders` } },
                },
                scales: { y: { ticks: { autoSkip: false } } },
            },
        });
    }
}

registry.category("actions").add("amwal_khulood_pos_sales_dashboard", PosSalesDashboard);
