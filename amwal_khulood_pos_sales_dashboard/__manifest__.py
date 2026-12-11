# -*- coding: utf-8 -*-
{
    'name': 'Amwal - Al Khulood POS Sales Dashboard',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Branch / POS / session sales dashboard with peak hour, heatmap, top products and refunds',
    'description': """
Al Khulood Sweets - POS Sales Dashboard
=======================================
Read-only OWL dashboard over POS orders. Nothing is loaded until a date range is applied;
the default view is yesterday (Bahrain time).

* Branch roll-up (warehouse) with the POS tills of each branch split inside it
* Peak hour (revenue / orders), hour x weekday heatmap
* Top products, category mix, payment methods, cashier ranking
* Session table (opening / closing, orders, sales, refunds)
* Refunds shown separately from sales

System parameters (Settings > Technical > System Parameters):
* amwal_khulood_pos_dashboard.timezone            (default Asia/Bahrain)
* amwal_khulood_pos_dashboard.exclude_config_ids  (comma separated pos.config ids, default 14 = MAIN STORE "Sales")

Built by Amwal W.L.L.
    """,
    'author': 'Amwal W.L.L.',
    'website': 'https://amwal.solutions',
    'depends': ['point_of_sale'],
    'data': [
        'data/config_data.xml',
        'views/menu.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'amwal_khulood_pos_sales_dashboard/static/src/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
