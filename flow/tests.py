from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from flow.models import (
    Billing_Details,
    Customer,
    Inventory_Category,
    Inv_Item,
    Inv_Stores,
    PO,
    PO_Invitem,
    Product_Category,
    Product_Master,
    Shipping_Details,
    Vendors,
    VendorItemMapping,
)

User = get_user_model()


def make_user(email, username, **kwargs):
    u = User(email=email, username=username, user_type="Parent", **kwargs)
    u.set_password("pass")
    u.is_active = True
    u.save()
    return u


def make_product_category(user, slug="test-cat"):
    return Product_Category.objects.create(
        user=user, prod_category="Test Category",
        prod_cat_slug=slug,
    )


def make_inv_store(user, slug="main-store"):
    return Inv_Stores.objects.create(
        user=user, inv_store="Main Store", inv_store_slug=slug,
    )


def make_inv_category(user):
    return Inventory_Category.objects.create(user=user, inv_category="Raw Materials")


def make_inv_item(user, name="Steel Rod", store=None, inv_cat=None):
    return Inv_Item.objects.create(
        user=user,
        item_name=name,
        unit="Kg",
        store=store,
        inv_cat=inv_cat,
    )


def make_vendor(user, name="ACME Supplies"):
    return Vendors.objects.create(
        user=user,
        vend_comname=name,
        first_name="John",
        last_name="Doe",
        vend_phn=9000000001,
        pin=400001,
        test="test",
    )


class CustomerModelTest(TestCase):
    def setUp(self):
        self.user = make_user("flow_user@example.com", "flow_user")

    def test_customer_code_auto_generated(self):
        cust = Customer.objects.create(
            user=self.user,
            cust_comname="Acme Corp",
            first_name="Jane",
            last_name="Doe",
            cust_phn=9876543210,
            pin=400001,
        )
        self.assertTrue(cust.cust_code.startswith("CLI-"))
        self.assertIn(str(self.user.id), cust.cust_code)

    def test_customer_code_unique(self):
        c1 = Customer.objects.create(
            user=self.user, cust_comname="Corp A",
            first_name="A", last_name="B",
            cust_phn=9000000001, pin=400001,
        )
        c2 = Customer.objects.create(
            user=self.user, cust_comname="Corp B",
            first_name="C", last_name="D",
            cust_phn=9000000002, pin=400002,
        )
        self.assertNotEqual(c1.cust_code, c2.cust_code)

    def test_customer_code_not_regenerated_on_update(self):
        cust = Customer.objects.create(
            user=self.user, cust_comname="Corp C",
            first_name="E", last_name="F",
            cust_phn=9000000003, pin=400003,
        )
        original_code = cust.cust_code
        cust.city = "Mumbai"
        cust.save()
        cust.refresh_from_db()
        self.assertEqual(cust.cust_code, original_code)

    def test_customer_str(self):
        cust = Customer.objects.create(
            user=self.user, cust_comname="MyCompany",
            first_name="X", last_name="Y",
            cust_phn=9000000004, pin=400004,
        )
        self.assertEqual(str(cust), "MyCompany")


class VendorModelTest(TestCase):
    def setUp(self):
        self.user = make_user("vend_user@example.com", "vend_user")

    def test_vendor_code_auto_generated(self):
        vendor = make_vendor(self.user)
        self.assertTrue(vendor.vend_code.startswith("VEN-"))
        self.assertIn(str(self.user.id), vendor.vend_code)

    def test_vendor_code_unique(self):
        v1 = make_vendor(self.user, "Vendor One")
        v2 = make_vendor(self.user, "Vendor Two")
        self.assertNotEqual(v1.vend_code, v2.vend_code)

    def test_vendor_code_preserved_on_update(self):
        vendor = make_vendor(self.user)
        original = vendor.vend_code
        vendor.city = "Pune"
        vendor.save()
        vendor.refresh_from_db()
        self.assertEqual(vendor.vend_code, original)

    def test_vendor_str(self):
        vendor = make_vendor(self.user, "GlobalSuppliers")
        self.assertEqual(str(vendor), "GlobalSuppliers")


class InvItemModelTest(TestCase):
    def setUp(self):
        self.user = make_user("inv_user@example.com", "inv_user")
        self.store = make_inv_store(self.user, slug="inv-store")
        self.inv_cat = make_inv_category(self.user)

    def test_inv_item_auto_generates_item_code(self):
        item = Inv_Item.objects.create(
            user=self.user, item_name="Copper Wire",
            unit="Kg", store=self.store,
        )
        self.assertNotEqual(item.item_code, "")
        self.assertIsNotNone(item.item_code)

    def test_inv_item_defaults(self):
        item = make_inv_item(self.user, store=self.store)
        self.assertEqual(item.current_stock, Decimal("0"))
        self.assertEqual(item.method, "FIFO")

    def test_inv_item_str(self):
        item = make_inv_item(self.user, name="Rubber Seal", store=self.store)
        self.assertIn("Rubber Seal", str(item))

    def test_item_code_unique_across_items(self):
        i1 = make_inv_item(self.user, "Item Alpha", store=self.store)
        i2 = make_inv_item(self.user, "Item Beta", store=self.store)
        self.assertNotEqual(i1.item_code, i2.item_code)


class VendorItemMappingTest(TestCase):
    def setUp(self):
        self.user = make_user("vim_user@example.com", "vim_user")
        self.store = make_inv_store(self.user, slug="vim-store")
        self.vendor = make_vendor(self.user)
        self.item = make_inv_item(self.user, store=self.store)

    def test_vendor_item_mapping_creation(self):
        mapping = VendorItemMapping.objects.create(
            vendor=self.vendor,
            inventory_item=self.item,
            standard_unit_price=Decimal("50.00"),
            lead_time_days=7,
        )
        self.assertEqual(mapping.vendor, self.vendor)
        self.assertEqual(mapping.inventory_item, self.item)
        self.assertEqual(mapping.standard_unit_price, Decimal("50.00"))

    def test_preferred_vendor_default_false(self):
        mapping = VendorItemMapping.objects.create(
            vendor=self.vendor,
            inventory_item=self.item,
            standard_unit_price=Decimal("100.00"),
        )
        self.assertFalse(mapping.is_preferred_vendor)


class POModelTest(TestCase):
    def setUp(self):
        self.user = make_user("po_user@example.com", "po_user")
        self.store = make_inv_store(self.user, slug="po-store")
        self.vendor = make_vendor(self.user)
        self.item = make_inv_item(self.user, store=self.store)
        self.billing = Billing_Details.objects.create(user=self.user, title="HQ", pin=400001)
        self.shipping = Shipping_Details.objects.create(user=self.user, title="Warehouse", pin=400002)

    def test_po_creation(self):
        po = PO.objects.create(
            user=self.user, vendor=self.vendor,
            billing_address=self.billing, shipping_address=self.shipping,
        )
        self.assertEqual(po.vendor, self.vendor)
        self.assertIsNotNone(po.po_id)

    def _make_po_line(self, po, quantity, received=Decimal("0")):
        return PO_Invitem.objects.create(
            user=self.user,
            po=po,
            inv_item=self.item,
            quantity=quantity,
            price=Decimal("10"),
            tax_rate=0.0,
            received_quantity=received,
            test="test",
        )

    def test_po_line_item_fulfillment_auto_sets_partial(self):
        po = PO.objects.create(
            user=self.user, vendor=self.vendor,
            billing_address=self.billing, shipping_address=self.shipping,
        )
        line = self._make_po_line(po, Decimal("100"), Decimal("50"))
        self.assertEqual(line.fulfillment, "Partial")

    def test_po_line_item_fulfilled(self):
        po = PO.objects.create(
            user=self.user, vendor=self.vendor,
            billing_address=self.billing, shipping_address=self.shipping,
        )
        line = self._make_po_line(po, Decimal("100"), Decimal("100"))
        self.assertEqual(line.fulfillment, "Yes")

    def test_po_line_item_not_received(self):
        po = PO.objects.create(
            user=self.user, vendor=self.vendor,
            billing_address=self.billing, shipping_address=self.shipping,
        )
        line = self._make_po_line(po, Decimal("100"), Decimal("0"))
        self.assertEqual(line.fulfillment, "No")

    def test_po_line_auto_calculates_item_value(self):
        po = PO.objects.create(
            user=self.user, vendor=self.vendor,
            billing_address=self.billing, shipping_address=self.shipping,
        )
        line = self._make_po_line(po, Decimal("10"), Decimal("0"))
        self.assertEqual(line.item_value, Decimal("100"))  # 10 * 10
