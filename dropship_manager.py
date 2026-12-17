#!/usr/bin/env python3
"""
Dropship Manager – Kali Edition (Donation-Supported / Fully Unlocked)
Single-file dropshipping dashboard with Shopify & AliExpress tools
and a built-in README / Shopify Setup Guide.
"""

import os
import sys
import csv
import json
import sqlite3
import webbrowser
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QTextEdit, QTableWidget,
    QTableWidgetItem, QTabWidget, QMessageBox, QFileDialog,
    QComboBox, QSpinBox, QDoubleSpinBox, QFormLayout,
    QDialog, QDialogButtonBox, QHeaderView, QGroupBox, QGridLayout,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

import requests

# Optional libraries (graceful fallback if not installed)
try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False

try:
    import matplotlib
    matplotlib.use("QtAgg")
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    FigureCanvasQTAgg = object
    Figure = None

try:
    from apify_client import ApifyClient
    APIFY_AVAILABLE = True
except ImportError:
    APIFY_AVAILABLE = False
    ApifyClient = None


# ── constants ────────────────────────────────────────────────────────────────
STRIPE_DONATION_LINK = "https://buy.stripe.com/9B64gz2sAffF1w2dyO4ko02"

APP_DIR = Path.home() / ".dropship_manager"
APP_DIR.mkdir(exist_ok=True)
DB_PATH = APP_DIR / "dropship.db"
SUPPORT_PATH = APP_DIR / "support.json"


# ── database helpers ─────────────────────────────────────────────────────────
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS stores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            platform TEXT DEFAULT 'shopify',
            domain TEXT,
            api_key TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            store_id INTEGER,
            title TEXT NOT NULL,
            supplier_url TEXT,
            cost REAL DEFAULT 0,
            price REAL DEFAULT 0,
            sku TEXT,
            stock INTEGER DEFAULT 0,
            image_url TEXT,
            description TEXT,
            status TEXT DEFAULT 'draft',
            created_at TEXT,
            FOREIGN KEY(store_id) REFERENCES stores(id)
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            store_id INTEGER,
            shopify_order_id TEXT,
            customer_name TEXT,
            customer_email TEXT,
            total REAL DEFAULT 0,
            status TEXT DEFAULT 'pending',
            tracking_number TEXT,
            carrier TEXT,
            created_at TEXT,
            FOREIGN KEY(store_id) REFERENCES stores(id)
        );
        CREATE TABLE IF NOT EXISTS pricing_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            rule_type TEXT DEFAULT 'multiplier',
            value REAL DEFAULT 2.0,
            min_margin REAL DEFAULT 0.20,
            active INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
    """)
    conn.commit()
    conn.close()


# ── support / donation tracker (optional, local only) ────────────────────────
class SupportTracker:
    def __init__(self):
        self.supported = False
        self.load()

    def load(self):
        if SUPPORT_PATH.exists():
            try:
                data = json.loads(SUPPORT_PATH.read_text())
                self.supported = bool(data.get("supported"))
            except Exception:
                pass

    def mark_supported(self):
        self.supported = True
        SUPPORT_PATH.write_text(json.dumps({
            "supported": True,
            "updated_at": datetime.now().isoformat()
        }))


# ── API clients ──────────────────────────────────────────────────────────────
class ShopifyClient:
    def __init__(self, domain, token):
        self.domain = domain.replace("https://", "").replace("http://", "").rstrip("/")
        self.token = token
        self.api_version = "2026-01"
        self.url = f"https://{self.domain}/admin/api/{self.api_version}/graphql.json"

    def _query(self, query, variables=None):
        resp = requests.post(
            self.url,
            json={"query": query, "variables": variables or {}},
            headers={
                "X-Shopify-Access-Token": self.token,
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()

    def fetch_products(self, limit=50):
        q = """
        query($first: Int!) {
          products(first: $first) {
            edges { node { id title handle status variants(first: 1) {
              edges { node { price sku inventoryQuantity } }
            } } }
          }
        }"""
        data = self._query(q, {"first": limit})
        return data.get("data", {}).get("products", {}).get("edges", [])

    def fetch_orders(self, limit=50):
        q = """
        query($first: Int!) {
          orders(first: $first, reverse: true) {
            edges { node { id name totalPriceSet { shopMoney { amount } }
              customer { displayName email }
              displayFulfillmentStatus createdAt
            } }
          }
        }"""
        data = self._query(q, {"first": limit})
        return data.get("data", {}).get("orders", {}).get("edges", [])

    def create_product(self, title, price, description="", sku=""):
        q = """
        mutation($input: ProductInput!) {
          productCreate(input: $input) {
            product { id title }
            userErrors { field message }
          }
        }"""
        variables = {
            "input": {
                "title": title,
                "descriptionHtml": description,
                "variants": [{"price": str(price), "sku": sku}],
            }
        }
        return self._query(q, variables)


class AliExpressClient:
    ACTOR_ID = "hinoki/aliexpress-scraper"

    def __init__(self, apify_token=None):
        self.token = apify_token
        self.client = (
            ApifyClient(apify_token)
            if (APIFY_AVAILABLE and apify_token)
            else None
        )

    def search(self, keyword, max_results=20):
        if not self.client:
            return []
        run_input = {"searchTerms": keyword, "maxResults": max_results}
        run = self.client.actor(self.ACTOR_ID).call(run_input=run_input)
        items = []
        for item in self.client.dataset(run["defaultDatasetId"]).iterate_items():
            items.append(item)
        return items


# ── styling ──────────────────────────────────────────────────────────────────
DARK_QSS = """
QWidget { background: #1e1e2e; color: #cdd6f4; font-size: 13px; }
QMainWindow, QDialog { background: #181825; }
QTabWidget::pane { border: 1px solid #313244; background: #1e1e2e; }
QTabBar::tab { background: #313244; color: #cdd6f4; padding: 8px 18px;
               border-top-left-radius: 6px; border-top-right-radius: 6px; margin: 2px; }
QTabBar::tab:selected { background: #89b4fa; color: #1e1e2e; font-weight: bold; }
QPushButton { background: #89b4fa; color: #1e1e2e; border: none; padding: 8px 16px;
              border-radius: 6px; font-weight: bold; }
QPushButton:hover { background: #b4d0fb; }
QPushButton:disabled { background: #45475a; color: #6c7086; }
QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #313244; border: 1px solid #45475a; border-radius: 4px;
    padding: 6px; color: #cdd6f4;
}
QTableWidget { background: #1e1e2e; gridline-color: #313244;
               selection-background-color: #89b4fa; selection-color: #1e1e2e; }
QHeaderView::section { background: #313244; color: #cdd6f4; padding: 6px;
                       border: none; font-weight: bold; }
QGroupBox { border: 1px solid #313244; border-radius: 6px; margin-top: 10px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #89b4fa; }
QProgressBar { border: 1px solid #313244; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: #a6e3a1; }
QListWidget { background: #1e1e2e; border: 1px solid #313244; }
"""


# ── utility widgets ──────────────────────────────────────────────────────────
class MplCanvas(FigureCanvasQTAgg):
    def __init__(self, parent=None, width=5, height=3, dpi=100):
        if not MATPLOTLIB_AVAILABLE:
            super().__init__()
            return
        fig = Figure(figsize=(width, height), dpi=dpi, facecolor="#1e1e2e")
        self.axes = fig.add_subplot(111)
        self.axes.set_facecolor("#1e1e2e")
        super().__init__(fig)
        if parent:
            self.setParent(parent)


# ── main window ──────────────────────────────────────────────────────────────
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.support = SupportTracker()
        self.setWindowTitle("Dropship Manager – Kali Edition")
        self.resize(1200, 800)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # header
        header = QHBoxLayout()
        title = QLabel("🚀 Dropship Manager")
        title.setFont(QFont("Sans", 22, QFont.Bold))
        title.setStyleSheet("color:#89b4fa;")
        header.addWidget(title)
        header.addStretch()

        self.btn_donate_top = QPushButton("❤️ Donate")
        self.btn_donate_top.setStyleSheet(
            "background:#f5c2e7; color:#1e1e2e; font-weight:bold; padding:8px 18px;"
        )
        self.btn_donate_top.clicked.connect(self.open_donation_link)
        header.addWidget(self.btn_donate_top)

        self.status_lbl = QLabel(
            "❤️ Supported" if self.support.supported else "✅ All Tools Unlocked"
        )
        self.status_lbl.setStyleSheet("color:#a6e3a1; font-weight:bold;")
        header.addWidget(self.status_lbl)
        root.addLayout(header)

        # tabs
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        self._build_dashboard()
        self._build_products()
        self._build_orders()
        self._build_stores()
        self._build_pricing()
        self._build_analytics()
        self._build_settings()
        self._build_readme()

        self.refresh_all()
        self.refresh_chart()

    def open_donation_link(self):
        webbrowser.open(STRIPE_DONATION_LINK)
        self.dash_log.append("Opened Stripe donation page.")

    # ── dashboard ────────────────────────────────────────────────────────
    def _build_dashboard(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        gb = QGroupBox("Overview")
        gl = QGridLayout(gb)
        self.lbl_products = QLabel("0")
        self.lbl_orders = QLabel("0")
        self.lbl_revenue = QLabel("$0.00")
        self.lbl_stores = QLabel("0")
        for i, (lbl, val) in enumerate([
            ("Products", self.lbl_products),
            ("Orders", self.lbl_orders),
            ("Revenue", self.lbl_revenue),
            ("Stores", self.lbl_stores),
        ]):
            gl.addWidget(QLabel(lbl), 0, i)
            gl.addWidget(val, 1, i)
            val.setFont(QFont("Sans", 18, QFont.Bold))
        lay.addWidget(gb)

        self.dash_log = QTextEdit()
        self.dash_log.setReadOnly(True)
        lay.addWidget(QLabel("Activity log"))
        lay.addWidget(self.dash_log)
        self.tabs.addTab(w, "Dashboard")

    # ── products ─────────────────────────────────────────────────────────
    def _build_products(self):
        w = QWidget()
        lay = QVBoxLayout(w)

        bar = QHBoxLayout()
        self.btn_add_product = QPushButton("➕ Add product")
        self.btn_add_product.clicked.connect(self.add_product_dialog)
        self.btn_research = QPushButton("🔍 Research (AliExpress)")
        self.btn_research.clicked.connect(self.research_products)
        self.btn_push_shopify = QPushButton("📤 Push to Shopify")
        self.btn_push_shopify.clicked.connect(self.push_to_shopify)
        self.btn_delete_product = QPushButton("🗑️ Delete selected")
        self.btn_delete_product.clicked.connect(self.delete_selected_product)
        self.btn_export_products = QPushButton("📄 Export CSV")
        self.btn_export_products.clicked.connect(self.export_products_csv)

        bar.addWidget(self.btn_add_product)
        bar.addWidget(self.btn_research)
        bar.addWidget(self.btn_push_shopify)
        bar.addWidget(self.btn_delete_product)
        bar.addWidget(self.btn_export_products)
        bar.addStretch()
        lay.addLayout(bar)

        self.product_table = QTableWidget(0, 7)
        self.product_table.setHorizontalHeaderLabels(
            ["ID", "Title", "Cost", "Price", "Stock", "Status", "Supplier URL"]
        )
        self.product_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.product_table)
        self.tabs.addTab(w, "Products")

    def add_product_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Add product")
        form = QFormLayout(dlg)
        title = QLineEdit()
        cost = QDoubleSpinBox()
        cost.setRange(0, 99999)
        cost.setDecimals(2)
        price = QDoubleSpinBox()
        price.setRange(0, 99999)
        price.setDecimals(2)
        stock = QSpinBox()
        stock.setRange(0, 999999)
        url = QLineEdit()
        sku = QLineEdit()
        desc = QLineEdit()

        form.addRow("Title:", title)
        form.addRow("Cost ($):", cost)
        form.addRow("Selling price ($):", price)
        form.addRow("Stock:", stock)
        form.addRow("Supplier URL:", url)
        form.addRow("SKU:", sku)
        form.addRow("Description:", desc)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)

        if dlg.exec() == QDialog.Accepted:
            conn = get_conn()
            conn.execute(
                "INSERT INTO products "
                "(title,cost,price,stock,supplier_url,sku,description,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    title.text().strip() or "Untitled",
                    cost.value(),
                    price.value(),
                    stock.value(),
                    url.text().strip(),
                    sku.text().strip(),
                    desc.text().strip(),
                    datetime.now().isoformat(),
                ),
            )
            conn.commit()
            conn.close()
            self.refresh_products()
            self.refresh_counts()
            self.dash_log.append(f"Added product: {title.text()}")

    def delete_selected_product(self):
        row = self.product_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select product", "Choose a product row first.")
            return
        pid = self.product_table.item(row, 0).text()
        conn = get_conn()
        conn.execute("DELETE FROM products WHERE id=?", (pid,))
        conn.commit()
        conn.close()
        self.refresh_products()
        self.refresh_counts()
        self.dash_log.append(f"Deleted product ID {pid}.")

    def export_products_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Products CSV", "products.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        conn = get_conn()
        rows = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
        conn.close()
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["ID", "Title", "Cost", "Price", "Stock", "SKU", "Supplier URL"])
            for r in rows:
                writer.writerow([
                    r["id"], r["title"], r["cost"], r["price"],
                    r["stock"], r["sku"], r["supplier_url"]
                ])
        self.dash_log.append(f"Exported {len(rows)} products to {path}")

    def research_products(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("AliExpress research")
        form = QFormLayout(dlg)
        keyword = QLineEdit()
        token = QLineEdit()
        token.setPlaceholderText("Apify API token (optional)")
        form.addRow("Search keyword:", keyword)
        form.addRow("Apify token:", token)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)
        if dlg.exec() != QDialog.Accepted:
            return
        client = AliExpressClient(token.text().strip() or None)
        if not client.client:
            QMessageBox.information(
                self,
                "No token",
                "Enter an Apify API token to use live AliExpress research.\n"
                "You can also add products manually.",
            )
            return
        self.dash_log.append("Searching AliExpress…")
        QApplication.processEvents()
        try:
            items = client.search(keyword.text(), 20)
        except Exception as exc:
            QMessageBox.warning(self, "Research failed", str(exc))
            return
        if not items:
            QMessageBox.information(self, "No results", "No products found.")
            return
        conn = get_conn()
        for it in items:
            conn.execute(
                "INSERT INTO products (title,cost,supplier_url,created_at) VALUES (?,?,?,?)",
                (
                    it.get("title", "Untitled"),
                    float(it.get("price", 0) or 0),
                    it.get("url", ""),
                    datetime.now().isoformat(),
                ),
            )
        conn.commit()
        conn.close()
        self.refresh_products()
        self.refresh_counts()
        self.dash_log.append(f"Imported {len(items)} products.")

    def push_to_shopify(self):
        store = self._get_active_store()
        if not store:
            QMessageBox.warning(
                self, "No store", "Add a Shopify store first (Stores tab)."
            )
            return
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM products WHERE store_id IS NULL OR store_id=?",
            (store["id"],),
        ).fetchall()
        conn.close()
        if not rows:
            QMessageBox.information(self, "Nothing to push", "No products to push.")
            return
        client = ShopifyClient(store["domain"], store["api_key"])
        ok = 0
        for r in rows:
            try:
                client.create_product(
                    r["title"], r["price"], r["description"] or "", r["sku"] or ""
                )
                ok += 1
            except Exception as exc:
                self.dash_log.append(f"❌ {r['title']}: {exc}")
        self.dash_log.append(f"✅ Pushed {ok} products to Shopify.")
        self.refresh_products()

    # ── orders ───────────────────────────────────────────────────────────
    def _build_orders(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        btn_fetch = QPushButton("🔄 Fetch orders from Shopify")
        btn_fetch.clicked.connect(self.fetch_orders)
        btn_fulfill = QPushButton("📦 Mark fulfilled")
        btn_fulfill.clicked.connect(self.fulfill_order)
        bar.addWidget(btn_fetch)
        bar.addWidget(btn_fulfill)
        bar.addStretch()
        lay.addLayout(bar)
        self.order_table = QTableWidget(0, 6)
        self.order_table.setHorizontalHeaderLabels(
            ["Order", "Customer", "Email", "Total", "Status", "Tracking"]
        )
        self.order_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.order_table)
        self.tabs.addTab(w, "Orders")

    def fetch_orders(self):
        store = self._get_active_store()
        if not store:
            QMessageBox.warning(self, "No store", "Add a Shopify store first.")
            return
        client = ShopifyClient(store["domain"], store["api_key"])
        try:
            edges = client.fetch_orders(50)
        except Exception as exc:
            QMessageBox.warning(self, "Shopify error", str(exc))
            return
        conn = get_conn()
        for e in edges:
            n = e["node"]
            total = n.get("totalPriceSet", {}).get("shopMoney", {}).get("amount", 0)
            cust = n.get("customer") or {}
            conn.execute(
                """INSERT OR IGNORE INTO orders
                   (store_id, shopify_order_id, customer_name, customer_email,
                    total, status, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    store["id"],
                    n.get("id"),
                    cust.get("displayName"),
                    cust.get("email"),
                    float(total),
                    n.get("displayFulfillmentStatus", "pending"),
                    datetime.now().isoformat(),
                ),
            )
        conn.commit()
        conn.close()
        self.refresh_orders()
        self.refresh_counts()
        self.refresh_chart()
        self.dash_log.append(f"Fetched {len(edges)} orders.")

    def fulfill_order(self):
        row = self.order_table.currentRow()
        if row < 0:
            QMessageBox.information(
                self, "Select an order", "Choose an order row first."
            )
            return
        order_id = self.order_table.item(row, 0).text()
        conn = get_conn()
        conn.execute(
            "UPDATE orders SET status='fulfilled' WHERE shopify_order_id=?",
            (order_id,),
        )
        conn.commit()
        conn.close()
        self.refresh_orders()
        self.refresh_chart()
        self.dash_log.append(f"Order {order_id} marked fulfilled.")

    # ── stores ───────────────────────────────────────────────────────────
    def _build_stores(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.store_name = QLineEdit()
        self.store_domain = QLineEdit()
        self.store_domain.setPlaceholderText("your-store.myshopify.com")
        self.store_token = QLineEdit()
        self.store_token.setEchoMode(QLineEdit.Password)
        form.addRow("Store name:", self.store_name)
        form.addRow("Shopify domain:", self.store_domain)
        form.addRow("Admin API token:", self.store_token)
        btn = QPushButton("➕ Add / connect store")
        btn.clicked.connect(self.add_store)
        form.addRow(btn)
        lay.addLayout(form)

        self.store_table = QTableWidget(0, 3)
        self.store_table.setHorizontalHeaderLabels(["Name", "Domain", "Created"])
        self.store_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.store_table)
        self.tabs.addTab(w, "Stores")

    def add_store(self):
        name = self.store_name.text().strip()
        domain = self.store_domain.text().strip()
        token = self.store_token.text().strip()
        if not name or not domain or not token:
            QMessageBox.warning(self, "Missing data", "Fill all store fields.")
            return
        conn = get_conn()
        conn.execute(
            "INSERT INTO stores (name, domain, api_key, created_at) VALUES (?,?,?,?)",
            (name, domain, token, datetime.now().isoformat()),
        )
        conn.commit()
        conn.close()
        self.refresh_stores()
        self.refresh_counts()
        self.store_name.clear()
        self.store_domain.clear()
        self.store_token.clear()
        self.dash_log.append(f'Store "{name}" connected.')

    # ── pricing rules ────────────────────────────────────────────────────
    def _build_pricing(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        gb = QGroupBox("Add pricing rule & profit calculator")
        form = QFormLayout(gb)
        self.rule_name = QLineEdit()
        self.rule_type = QComboBox()
        self.rule_type.addItems(["multiplier", "fixed"])
        self.rule_value = QDoubleSpinBox()
        self.rule_value.setRange(0, 1000)
        self.rule_value.setValue(2.0)
        self.rule_margin = QDoubleSpinBox()
        self.rule_margin.setRange(0, 1)
        self.rule_margin.setValue(0.20)
        form.addRow("Rule name:", self.rule_name)
        form.addRow("Type:", self.rule_type)
        form.addRow("Value:", self.rule_value)
        form.addRow("Min margin:", self.rule_margin)
        btn = QPushButton("Save rule")
        btn.clicked.connect(self.save_rule)
        form.addRow(btn)
        lay.addWidget(gb)

        # Quick profit calculator
        calc_box = QGroupBox("Quick Profit Calculator")
        ch = QHBoxLayout(calc_box)
        self.calc_cost = QDoubleSpinBox()
        self.calc_cost.setRange(0, 99999)
        self.calc_cost.setPrefix("Cost $ ")
        self.calc_sell = QDoubleSpinBox()
        self.calc_sell.setRange(0, 99999)
        self.calc_sell.setPrefix("Sell $ ")
        self.calc_sell.setValue(29.99)
        btn_calc = QPushButton("Calculate Margin")
        self.calc_result = QLabel("Profit: $0.00 | Margin: 0%")
        btn_calc.clicked.connect(self.calculate_margin)
        ch.addWidget(self.calc_cost)
        ch.addWidget(self.calc_sell)
        ch.addWidget(btn_calc)
        ch.addWidget(self.calc_result)
        lay.addWidget(calc_box)

        self.rule_table = QTableWidget(0, 4)
        self.rule_table.setHorizontalHeaderLabels(
            ["Name", "Type", "Value", "Min margin"]
        )
        self.rule_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.rule_table)
        self.tabs.addTab(w, "Pricing Rules")

    def save_rule(self):
        conn = get_conn()
        conn.execute(
            "INSERT INTO pricing_rules (name, rule_type, value, min_margin) VALUES (?,?,?,?)",
            (
                self.rule_name.text() or "Unnamed",
                self.rule_type.currentText(),
                self.rule_value.value(),
                self.rule_margin.value(),
            ),
        )
        conn.commit()
        conn.close()
        self.refresh_pricing()
        self.dash_log.append("Pricing rule saved.")

    def calculate_margin(self):
        cost = self.calc_cost.value()
        sell = self.calc_sell.value()
        profit = sell - cost
        margin = (profit / sell * 100) if sell > 0 else 0
        self.calc_result.setText(f"Profit: ${profit:.2f} | Margin: {margin:.1f}%")

    # ── analytics ────────────────────────────────────────────────────────
    def _build_analytics(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.canvas = MplCanvas(self, width=8, height=4)
        lay.addWidget(self.canvas)
        btn_refresh = QPushButton("Refresh chart")
        btn_refresh.clicked.connect(self.refresh_chart)
        lay.addWidget(btn_refresh)
        self.tabs.addTab(w, "Analytics")

    def refresh_chart(self):
        if not MATPLOTLIB_AVAILABLE or not PANDAS_AVAILABLE:
            return
        conn = get_conn()
        df = pd.read_sql_query(
            "SELECT status, COUNT(*) as count FROM orders GROUP BY status", conn
        )
        conn.close()
        self.canvas.axes.clear()
        if not df.empty:
            self.canvas.axes.bar(df["status"], df["count"], color="#89b4fa")
            self.canvas.axes.set_title("Orders by status", color="#cdd6f4")
            self.canvas.axes.tick_params(colors="#cdd6f4")
        else:
            self.canvas.axes.text(
                0.5, 0.5, "No orders yet",
                ha="center", va="center", color="#cdd6f4", fontsize=14
            )
        self.canvas.draw()

    # ── settings / donations ─────────────────────────────────────────────
    def _build_settings(self):
        w = QWidget()
        lay = QVBoxLayout(w)

        donate = QGroupBox("❤️ Support This Project (Optional Donation)")
        dl = QVBoxLayout(donate)

        info = QLabel(
            "All tools in Dropship Manager are completely unlocked and free to use.\n"
            "If this program saves you time or helps your store grow, you can support\n"
            "development with a donation via Stripe."
        )
        info.setWordWrap(True)
        dl.addWidget(info)

        btn_donate = QPushButton("❤️ Donate via Stripe")
        btn_donate.setStyleSheet(
            "background:#a6e3a1; color:#1e1e2e; font-size:16px; "
            "font-weight:bold; padding:14px; border-radius:8px;"
        )
        btn_donate.clicked.connect(self.open_donation_link)
        dl.addWidget(btn_donate)

        link_row = QHBoxLayout()
        link_edit = QLineEdit(STRIPE_DONATION_LINK)
        link_edit.setReadOnly(True)
        btn_copy = QPushButton("Copy link")
        btn_copy.clicked.connect(
            lambda: QApplication.clipboard().setText(STRIPE_DONATION_LINK)
        )
        link_row.addWidget(link_edit)
        link_row.addWidget(btn_copy)
        dl.addLayout(link_row)

        btn_thanks = QPushButton("☕ I donated — mark as supported")
        btn_thanks.clicked.connect(self.mark_donated)
        dl.addWidget(btn_thanks)

        self.donate_status = QLabel(
            "Thank you for supporting the project! ❤️"
            if self.support.supported
            else "Donations are optional and never lock any features."
        )
        self.donate_status.setStyleSheet(
            "color:#a6e3a1; font-weight:bold;"
            if self.support.supported
            else "color:#cdd6f4;"
        )
        dl.addWidget(self.donate_status)
        lay.addWidget(donate)

        api_box = QGroupBox("API keys (optional)")
        af = QFormLayout(api_box)
        self.apify_key = QLineEdit()
        self.apify_key.setPlaceholderText(
            "Apify API token for AliExpress research"
        )
        af.addRow("Apify token:", self.apify_key)
        lay.addWidget(api_box)
        lay.addStretch()

        self.tabs.addTab(w, "Settings")

    def mark_donated(self):
        self.support.mark_supported()
        self.status_lbl.setText("❤️ Supported")
        self.donate_status.setText("Thank you for supporting the project! ❤️")
        self.donate_status.setStyleSheet("color:#a6e3a1; font-weight:bold;")
        self.dash_log.append("Marked project as supported (donation).")

    # ── README / Shopify Setup Guide ─────────────────────────────────────
    def _build_readme(self):
        w = QWidget()
        lay = QVBoxLayout(w)

        header = QLabel("📖 README — How to Set Up & Use Dropship Manager with Shopify")
        header.setFont(QFont("Sans", 16, QFont.Bold))
        header.setStyleSheet("color:#89b4fa; padding:4px;")
        lay.addWidget(header)

        readme = QTextEdit()
        readme.setReadOnly(True)
        readme.setHtml("""
        <style>
            body { color: #cdd6f4; font-size: 13px; line-height: 1.5; }
            h2 { color: #89b4fa; }
            h3 { color: #a6e3a1; }
            code { background: #313244; padding: 2px 5px; border-radius: 3px; color: #f9e2af; }
            li { margin-bottom: 4px; }
        </style>

        <h2>1. What This Program Does</h2>
        <p><b>Dropship Manager</b> is a desktop control panel for dropshipping stores.
        It connects to your <b>Shopify</b> store via Shopify's official Admin API so you can:
        manage products locally, push products to Shopify, fetch orders, mark orders as
        fulfilled, track pricing rules, and view simple order analytics.</p>
        <p><i>Note: "Shopify" is the e-commerce platform. This program does not connect to Spotify (music).</i></p>

        <h2>2. Prerequisites</h2>
        <ul>
            <li>Python 3.10+ on Kali Linux</li>
            <li>PySide6 and requests installed:
                <br><code>pip install --break-system-packages PySide6 requests</code></li>
            <li>A Shopify store (any plan)</li>
            <li>Shopify Admin API access token</li>
        </ul>

        <h2>3. How to Set Up Shopify (Step-by-Step)</h2>
        <h3>Step A — Open Shopify Admin</h3>
        <ol>
            <li>Log in to your Shopify admin at <code>https://admin.shopify.com</code>.</li>
            <li>Pick the store you want to manage.</li>
        </ol>

        <h3>Step B — Create a Custom App & Get an Admin API Token</h3>
        <ol>
            <li>In Shopify Admin, click <b>Settings</b> (bottom-left).</li>
            <li>Click <b>Apps and sales channels</b>.</li>
            <li>Click <b>Develop apps</b>. If prompted, click <b>Allow custom app development</b>.</li>
            <li>Click <b>Create an app</b>, name it <code>Dropship Manager</code>, and click <b>Create app</b>.</li>
            <li>Open the <b>Configuration</b> tab → under <b>Admin API integration</b>, click <b>Configure</b>.</li>
            <li>Enable these scopes:
                <ul>
                    <li><code>read_products</code></li>
                    <li><code>write_products</code></li>
                    <li><code>read_orders</code></li>
                    <li><code>write_orders</code> (or <code>read_fulfillments</code> / <code>write_fulfillments</code>)</li>
                </ul>
            </li>
            <li>Click <b>Save</b>.</li>
            <li>Go to the <b>API credentials</b> tab → click <b>Install app</b> → confirm.</li>
            <li>Reveal the <b>Admin API access token</b> (it starts with <code>shpat_</code>) and copy it immediately. Shopify only shows it once.</li>
        </ol>
        <p>Your store domain looks like: <code>your-store-name.myshopify.com</code>.</p>

        <h2>4. Connecting Your Shopify Store in Dropship Manager</h2>
        <ol>
            <li>Open the <b>Stores</b> tab.</li>
            <li><b>Store name:</b> any label, e.g. <code>My Main Store</code>.</li>
            <li><b>Shopify domain:</b> <code>your-store-name.myshopify.com</code> (no https://).</li>
            <li><b>Admin API token:</b> paste the <code>shpat_...</code> token.</li>
            <li>Click <b>➕ Add / connect store</b>. It is saved locally in <code>~/.dropship_manager/dropship.db</code>.</li>
        </ol>

        <h2>5. How to Use Each Tab with Shopify</h2>
        <h3>📦 Products Tab</h3>
        <ul>
            <li><b>➕ Add product:</b> create a product locally with title, cost, selling price, stock, SKU, description, supplier URL.</li>
            <li><b>🔍 Research (AliExpress):</b> import products using an optional Apify API token.</li>
            <li><b>📤 Push to Shopify:</b> sends your local products to the connected Shopify store using <code>productCreate</code>.</li>
            <li><b>🗑️ Delete selected / 📄 Export CSV:</b> manage or back up your local product list.</li>
        </ul>

        <h3>🧾 Orders Tab</h3>
        <ul>
            <li><b>🔄 Fetch orders from Shopify:</b> pulls your 50 most recent Shopify orders into the local table.</li>
            <li><b>📦 Mark fulfilled:</b> updates the selected order's local status to <code>fulfilled</code>.</li>
        </ul>

        <h3>🏪 Stores Tab</h3>
        <ul>
            <li>Connect multiple Shopify stores; the most recently added store is the active one used for pushing products and fetching orders.</li>
        </ul>

        <h3>💰 Pricing Rules Tab</h3>
        <ul>
            <li>Save multiplier/fixed markup rules and use the <b>Quick Profit Calculator</b> to check profit and margin before setting prices.</li>
        </ul>

        <h3>📊 Analytics Tab</h3>
        <ul>
            <li>Shows a bar chart of orders grouped by status (requires pandas & matplotlib).</li>
            <li>Install optional chart libs: <code>pip install --break-system-packages pandas matplotlib</code></li>
        </ul>

        <h2>6. Common Shopify Errors & Fixes</h2>
        <ul>
            <li><b>401 / 403 Unauthorized:</b> Token is wrong or missing scopes. Re-check <code>read_products</code>, <code>write_products</code>, <code>read_orders</code>.</li>
            <li><b>404 Not Found:</b> Domain must be <code>your-store.myshopify.com</code> (no https:// or path).</li>
            <li><b>"No store":</b> Add a store in the Stores tab first.</li>
            <li><b>Token not visible again:</b> Shopify shows the Admin API token only once; reinstall the app or create a new token if lost.</li>
        </ul>

        <h2>7. Donations</h2>
        <p>All features are unlocked. If this tool helps you, you can optionally donate via the button in the header or Settings tab:
        <code>https://buy.stripe.com/9B64gz2sAffF1w2dyO4ko02</code></p>
        """)
        lay.addWidget(readme)
        self.tabs.addTab(w, "📖 README")

    # ── refresh helpers ──────────────────────────────────────────────────
    def refresh_all(self):
        self.refresh_products()
        self.refresh_orders()
        self.refresh_stores()
        self.refresh_pricing()
        self.refresh_counts()

    def refresh_counts(self):
        conn = get_conn()
        p = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        o = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        r = conn.execute("SELECT COALESCE(SUM(total),0) FROM orders").fetchone()[0]
        s = conn.execute("SELECT COUNT(*) FROM stores").fetchone()[0]
        conn.close()
        self.lbl_products.setText(str(p))
        self.lbl_orders.setText(str(o))
        self.lbl_revenue.setText(f"${r:,.2f}")
        self.lbl_stores.setText(str(s))

    def refresh_products(self):
        conn = get_conn()
        rows = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
        conn.close()
        self.product_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.product_table.setItem(i, 0, QTableWidgetItem(str(r["id"])))
            self.product_table.setItem(i, 1, QTableWidgetItem(r["title"]))
            self.product_table.setItem(i, 2, QTableWidgetItem(f"${r['cost']:.2f}"))
            self.product_table.setItem(i, 3, QTableWidgetItem(f"${r['price']:.2f}"))
            self.product_table.setItem(i, 4, QTableWidgetItem(str(r["stock"])))
            self.product_table.setItem(i, 5, QTableWidgetItem(r["status"]))
            self.product_table.setItem(
                i, 6, QTableWidgetItem(r["supplier_url"] or "")
            )

    def refresh_orders(self):
        conn = get_conn()
        rows = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
        conn.close()
        self.order_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.order_table.setItem(
                i, 0, QTableWidgetItem(r["shopify_order_id"] or "")
            )
            self.order_table.setItem(
                i, 1, QTableWidgetItem(r["customer_name"] or "")
            )
            self.order_table.setItem(
                i, 2, QTableWidgetItem(r["customer_email"] or "")
            )
            self.order_table.setItem(
                i, 3, QTableWidgetItem(f"${r['total']:.2f}")
            )
            self.order_table.setItem(i, 4, QTableWidgetItem(r["status"]))
            self.order_table.setItem(
                i, 5, QTableWidgetItem(r["tracking_number"] or "")
            )

    def refresh_stores(self):
        conn = get_conn()
        rows = conn.execute("SELECT * FROM stores ORDER BY id DESC").fetchall()
        conn.close()
        self.store_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.store_table.setItem(i, 0, QTableWidgetItem(r["name"]))
            self.store_table.setItem(i, 1, QTableWidgetItem(r["domain"]))
            self.store_table.setItem(
                i, 2, QTableWidgetItem(r["created_at"] or "")
            )

    def refresh_pricing(self):
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM pricing_rules ORDER BY id DESC"
        ).fetchall()
        conn.close()
        self.rule_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.rule_table.setItem(i, 0, QTableWidgetItem(r["name"]))
            self.rule_table.setItem(i, 1, QTableWidgetItem(r["rule_type"]))
            self.rule_table.setItem(i, 2, QTableWidgetItem(str(r["value"])))
            self.rule_table.setItem(i, 3, QTableWidgetItem(str(r["min_margin"])))

    def _get_active_store(self):
        conn = get_conn()
        row = conn.execute(
            "SELECT * FROM stores ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        return row


# ── entry point ──────────────────────────────────────────────────────────────
def main():
    init_db()
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_QSS)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()