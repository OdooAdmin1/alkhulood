# -*- coding: utf-8 -*-
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

PARAM = 'amwal_khulood_pos_dashboard.'
MAX_DAYS = 92
SESSION_LIMIT = 300
TOP_N = 15


def _blank():
    return {'sales': 0.0, 'refunds': 0.0, 'refund_count': 0, 'orders': 0}


class AmwalKhuloodPosDashboard(models.AbstractModel):
    _name = 'amwal.khulood.pos.dashboard'
    _description = 'Al Khulood POS Sales Dashboard'

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @api.model
    def _check_access(self):
        user = self.env.user
        if not (user.has_group('point_of_sale.group_pos_manager') or user.has_group('base.group_system')):
            raise AccessError(_("You are not allowed to open the POS Sales Dashboard."))

    @api.model
    def _tz_name(self):
        return self.env['ir.config_parameter'].sudo().get_param(PARAM + 'timezone') or 'Asia/Bahrain'

    @api.model
    def _excluded_config_ids(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(PARAM + 'exclude_config_ids') or ''
        return [int(x) for x in raw.replace(' ', '').split(',') if x.isdigit()]

    @api.model
    def _configs(self):
        return self.env['pos.config'].with_context(active_test=False).search(
            [('id', 'not in', self._excluded_config_ids())], order='id')

    @api.model
    def _cashier_sql(self):
        """Return (joins, key_expr, name_expr). Uses the POS employee when pos_hr is installed."""
        cr = self.env.cr
        cr.execute("""
            SELECT table_name, column_name FROM information_schema.columns
             WHERE (table_name = 'pos_order' AND column_name = 'employee_id')
                OR (table_name = 'hr_employee' AND column_name = 'name')
        """)
        found = set(cr.fetchall())
        user_join = ("LEFT JOIN res_users ru ON ru.id = po.user_id "
                     "LEFT JOIN res_partner rp ON rp.id = ru.partner_id")
        if ('pos_order', 'employee_id') in found and ('hr_employee', 'name') in found:
            return (
                "LEFT JOIN hr_employee he ON he.id = po.employee_id " + user_join,
                "COALESCE(CASE WHEN po.employee_id IS NOT NULL THEN 'e' || po.employee_id::text END,"
                " 'u' || po.user_id::text, 'none')",
                "COALESCE(he.name, rp.name, 'Unknown')",
            )
        return (
            user_join,
            "COALESCE('u' || po.user_id::text, 'none')",
            "COALESCE(rp.name, 'Unknown')",
        )

    # ------------------------------------------------------------------
    # options (cheap: no order data touched)
    # ------------------------------------------------------------------
    @api.model
    def get_options(self):
        self._check_access()
        tzname = self._tz_name()
        today = datetime.now(ZoneInfo(tzname)).date()
        tills, branches = [], {}
        for cfg in self._configs():
            wh = cfg.picking_type_id.warehouse_id
            bid = wh.id or 0
            bname = wh.name or _("No warehouse")
            branches[bid] = bname
            tills.append({
                'id': cfg.id,
                'name': cfg.name + ("" if cfg.active else _(" (archived)")),
                'branch_id': bid,
            })
        categories = self.env['product.category'].search_read([], ['complete_name'], order='complete_name')
        currency = self.env.company.currency_id
        return {
            'tz': tzname,
            'today': today.isoformat(),
            'yesterday': (today - timedelta(days=1)).isoformat(),
            'tills': tills,
            'branches': [{'id': k, 'name': v} for k, v in sorted(branches.items(), key=lambda kv: kv[1])],
            'categories': [{'id': c['id'], 'name': c['complete_name']} for c in categories],
            'currency': currency.name,
            'decimals': currency.decimal_places,
            'max_days': MAX_DAYS,
        }

    # ------------------------------------------------------------------
    # main data
    # ------------------------------------------------------------------
    @api.model
    def get_dashboard_data(self, filters):
        self._check_access()
        filters = filters or {}
        tzname = self._tz_name()
        tz = ZoneInfo(tzname)
        d1 = fields.Date.from_string(filters.get('date_from'))
        d2 = fields.Date.from_string(filters.get('date_to'))
        if not d1 or not d2:
            raise UserError(_("Please choose a start and an end date."))
        if d2 < d1:
            raise UserError(_("The end date is before the start date."))
        days = (d2 - d1).days + 1
        if days > MAX_DAYS:
            raise UserError(_("Please select at most %s days at a time (you selected %s).", MAX_DAYS, days))

        # till selection: visible configs, narrowed by branch / till filters
        cfgs = self._configs()
        branch_ids = set(filters.get('branch_ids') or [])
        config_ids = set(filters.get('config_ids') or [])
        cfg_ids = [
            c.id for c in cfgs
            if (not branch_ids or (c.picking_type_id.warehouse_id.id or 0) in branch_ids)
            and (not config_ids or c.id in config_ids)
        ]
        cfg_names = {c.id: c.name for c in cfgs}

        utc = timezone.utc
        # index-friendly pre-filter on date_order, widened by a day each side; the exact
        # window is then applied on the session's local business date.
        lo = datetime.combine(d1, time.min, tzinfo=tz).astimezone(utc).replace(tzinfo=None) - timedelta(days=1)
        hi = datetime.combine(d2 + timedelta(days=1), time.min, tzinfo=tz).astimezone(utc).replace(tzinfo=None) + timedelta(days=1)

        warnings = []
        rows = []
        if cfg_ids:
            joins, ckey, cname = self._cashier_sql()
            params = {'tz': tzname, 'lo': lo, 'hi': hi, 'd1': d1, 'd2': d2, 'cfg': cfg_ids}
            extra = ""
            if filters.get('cashier_keys'):
                extra = " AND " + ckey + " = ANY(%(ckeys)s)"
                params['ckeys'] = [str(k) for k in filters['cashier_keys']]
            query = f"""
                SELECT po.id, ps.config_id, COALESCE(sw.id, 0), po.session_id,
                       {ckey}, {cname},
                       EXTRACT(hour FROM po.date_order AT TIME ZONE 'UTC' AT TIME ZONE %(tz)s)::int,
                       (ps.start_at AT TIME ZONE 'UTC' AT TIME ZONE %(tz)s)::date,
                       po.amount_total - po.amount_tax,
                       po.amount_total
                  FROM pos_order po
                  JOIN pos_session ps ON ps.id = po.session_id
                  JOIN pos_config pc ON pc.id = ps.config_id
             LEFT JOIN stock_picking_type spt ON spt.id = pc.picking_type_id
             LEFT JOIN stock_warehouse sw ON sw.id = spt.warehouse_id
                  {joins}
                 WHERE po.state IN ('paid', 'done', 'invoiced')
                   AND po.date_order >= %(lo)s AND po.date_order < %(hi)s
                   AND ps.config_id = ANY(%(cfg)s)
                   AND (ps.start_at AT TIME ZONE 'UTC' AT TIME ZONE %(tz)s)::date BETWEEN %(d1)s AND %(d2)s
                   {extra}
            """
            self.env.cr.execute(query, params)
            rows = self.env.cr.fetchall()

        # ---------------- aggregate in Python ----------------
        hours_sales = [0.0] * 24
        hours_orders = [0] * 24
        heat_sales = [[0.0] * 24 for i in range(7)]
        heat_orders = [[0] * 24 for i in range(7)]
        by_wh = defaultdict(lambda: dict(_blank(), hours=[0.0] * 24))
        by_cfg = defaultdict(_blank)
        by_sess = defaultdict(_blank)
        by_day = defaultdict(_blank)
        by_cashier = defaultdict(_blank)
        cashier_names = {}
        cfg_wh = {}
        sess_cfg = {}
        sales_ids = []
        tot_sales = tot_ref = 0.0
        n_orders = n_ref = 0

        for oid, cfg, wh, sess, ck, cn, hour, bdate, ex, tot in rows:
            ex = float(ex or 0.0)
            tot = float(tot or 0.0)
            cfg_wh[cfg] = wh
            sess_cfg[sess] = cfg
            cashier_names[ck] = cn
            targets = (by_wh[wh], by_cfg[cfg], by_sess[sess], by_day[bdate], by_cashier[ck])
            if tot < 0:
                for t in targets:
                    t['refunds'] += ex
                    t['refund_count'] += 1
                tot_ref += ex
                n_ref += 1
                continue
            for t in targets:
                t['sales'] += ex
                t['orders'] += 1
            by_wh[wh]['hours'][hour] += ex
            wd = bdate.weekday()
            hours_sales[hour] += ex
            hours_orders[hour] += 1
            heat_sales[wd][hour] += ex
            heat_orders[wd][hour] += 1
            tot_sales += ex
            n_orders += 1
            sales_ids.append(oid)

        def peak_of(hours):
            m = max(hours)
            return hours.index(m) if m > 0 else None

        peak_hour = peak_of(hours_sales)

        # branches
        wh_names = {w.id: w.name for w in self.env['stock.warehouse'].with_context(active_test=False).browse(
            [w for w in by_wh if w]).exists()}
        branches = []
        for wh, agg in by_wh.items():
            tills = [
                {'id': cid, 'name': cfg_names.get(cid, str(cid)), 'sales': round(a['sales'], 3), 'orders': a['orders']}
                for cid, a in sorted(by_cfg.items()) if cfg_wh.get(cid) == wh
            ]
            branches.append({
                'id': wh,
                'name': wh_names.get(wh, _("No warehouse")),
                'sales': round(agg['sales'], 3),
                'refunds': round(agg['refunds'], 3),
                'refund_count': agg['refund_count'],
                'net': round(agg['sales'] + agg['refunds'], 3),
                'orders': agg['orders'],
                'avg_ticket': round(agg['sales'] / agg['orders'], 3) if agg['orders'] else 0.0,
                'peak_hour': peak_of(agg['hours']),
                'tills': tills,
            })
        branches.sort(key=lambda b: -b['sales'])

        # product lines (sales orders only)
        products_rev, products_qty, categories = [], [], []
        if sales_ids:
            try:
                with self.env.cr.savepoint():
                    lparams = {'ids': sales_ids}
                    cat_clause = ""
                    if filters.get('category_ids'):
                        cat_clause = " AND pt.categ_id = ANY(%(cats)s)"
                        lparams['cats'] = list(filters['category_ids'])
                    self.env.cr.execute(f"""
                        SELECT pol.product_id, pt.categ_id, SUM(pol.qty), SUM(pol.price_subtotal)
                          FROM pos_order_line pol
                          JOIN product_product pp ON pp.id = pol.product_id
                          JOIN product_template pt ON pt.id = pp.product_tmpl_id
                         WHERE pol.order_id = ANY(%(ids)s){cat_clause}
                         GROUP BY pol.product_id, pt.categ_id
                    """, lparams)
                    prod = defaultdict(lambda: [0.0, 0.0])
                    cat = defaultdict(float)
                    for pid, cid, qty, rev in self.env.cr.fetchall():
                        prod[pid][0] += float(qty or 0.0)
                        prod[pid][1] += float(rev or 0.0)
                        cat[cid] += float(rev or 0.0)
                    total_rev = sum(v[1] for v in prod.values()) or 0.0
                    top_rev = sorted(prod.items(), key=lambda kv: -kv[1][1])[:TOP_N]
                    top_qty = sorted(prod.items(), key=lambda kv: -kv[1][0])[:TOP_N]
                    pids = list({pid for pid, _v in top_rev + top_qty})
                    recs = self.env['product.product'].with_context(
                        active_test=False, display_default_code=False).browse(pids)
                    pnames = {p.id: p.display_name for p in recs}

                    def pack(items):
                        return [{
                            'id': pid, 'name': pnames.get(pid, str(pid)),
                            'qty': round(v[0], 3), 'revenue': round(v[1], 3),
                            'share': round(v[1] / total_rev * 100, 1) if total_rev else 0.0,
                        } for pid, v in items]

                    products_rev, products_qty = pack(top_rev), pack(top_qty)
                    cnames = {c.id: c.name for c in self.env['product.category'].browse(list(cat)).exists()}
                    categories = sorted(
                        [{'name': cnames.get(cid, _("Uncategorised")), 'revenue': round(v, 3)} for cid, v in cat.items()],
                        key=lambda c: -c['revenue'])
            except Exception:
                _logger.exception("POS dashboard: product section failed")
                warnings.append(_("Product section could not be computed (see server log)."))

        # payment methods (sales orders only; amounts include VAT)
        payments = []
        if sales_ids:
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute("""
                        SELECT payment_method_id, SUM(amount) FROM pos_payment
                         WHERE pos_order_id = ANY(%s) GROUP BY payment_method_id
                    """, (sales_ids,))
                    pay = {pm: float(a or 0.0) for pm, a in self.env.cr.fetchall()}
                    pm_names = {m.id: m.name for m in self.env['pos.payment.method'].with_context(
                        active_test=False).browse(list(pay)).exists()}
                    payments = sorted(
                        [{'name': pm_names.get(k, str(k)), 'amount': round(v, 3)} for k, v in pay.items()],
                        key=lambda p: -p['amount'])
            except Exception:
                _logger.exception("POS dashboard: payment section failed")
                warnings.append(_("Payment section could not be computed (see server log)."))

        # sessions
        sessions, truncated = [], False
        if by_sess:
            def local(dt):
                return dt.replace(tzinfo=utc).astimezone(tz).strftime('%Y-%m-%d %H:%M') if dt else ''
            recs = self.env['pos.session'].browse(list(by_sess)).exists()
            recs = recs.sorted(key=lambda s: s.start_at or datetime.min, reverse=True)
            truncated = len(recs) > SESSION_LIMIT
            for s in recs[:SESSION_LIMIT]:
                a = by_sess[s.id]
                sessions.append({
                    'id': s.id, 'name': s.name,
                    'till': cfg_names.get(s.config_id.id, s.config_id.name),
                    'user': s.user_id.name or '',
                    'start': local(s.start_at), 'stop': local(s.stop_at),
                    'state': s.state,
                    'orders': a['orders'], 'sales': round(a['sales'], 3),
                    'refunds': round(a['refunds'], 3), 'refund_count': a['refund_count'],
                })

        cashiers = sorted(
            [{'key': k, 'name': cashier_names.get(k, k), 'sales': round(a['sales'], 3), 'orders': a['orders']}
             for k, a in by_cashier.items() if a['orders']],
            key=lambda c: -c['sales'])
        cashier_options = sorted(
            [{'id': k, 'name': n} for k, n in cashier_names.items()], key=lambda c: c['name'])

        daily = [
            {'date': d.isoformat(), 'sales': round(a['sales'], 3), 'orders': a['orders'],
             'refunds': round(a['refunds'], 3)}
            for d, a in sorted(by_day.items())
        ]

        top_branch = branches[0] if branches and branches[0]['sales'] > 0 else None
        kpis = {
            'sales': round(tot_sales, 3),
            'refunds': round(tot_ref, 3),
            'refund_count': n_ref,
            'net': round(tot_sales + tot_ref, 3),
            'orders': n_orders,
            'avg_ticket': round(tot_sales / n_orders, 3) if n_orders else 0.0,
            'peak_hour': peak_hour,
            'peak_hour_sales': round(hours_sales[peak_hour], 3) if peak_hour is not None else 0.0,
            'peak_hour_orders': hours_orders[peak_hour] if peak_hour is not None else 0,
            'top_product': products_rev[0] if products_rev else None,
            'top_branch': {'name': top_branch['name'], 'sales': top_branch['sales']} if top_branch else None,
        }
        return {
            'range': {'from': d1.isoformat(), 'to': d2.isoformat(), 'days': days},
            'kpis': kpis,
            'hours': {'sales': [round(v, 3) for v in hours_sales], 'orders': hours_orders},
            'heatmap': {
                'sales': [[round(v, 3) for v in r] for r in heat_sales],
                'orders': heat_orders,
            },
            'branches': branches,
            'daily': daily,
            'categories': categories,
            'payments': payments,
            'products_revenue': products_rev,
            'products_qty': products_qty,
            'cashiers': cashiers,
            'cashier_options': cashier_options,
            'sessions': sessions,
            'sessions_truncated': truncated,
            'warnings': warnings,
        }
