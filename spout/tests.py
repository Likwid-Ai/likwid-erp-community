from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from flow.models import Inv_Item, Inv_Stores, Product_Category
from spout.models import (
    AgentDecisionLog,
    Machinery,
    MaintenanceRule,
    Production_Plan,
    Production_WF,
)

User = get_user_model()


def make_user(email, username):
    u = User(email=email, username=username, user_type="Parent")
    u.set_password("pass")
    u.is_active = True
    u.save()
    return u


def make_product_category(user, slug="spout-cat"):
    return Product_Category.objects.create(
        user=user, prod_category="Metal Parts", prod_cat_slug=slug,
    )


def make_machinery(user, prod_cat, name="Lathe Machine", pool=False, cpm=None):
    return Machinery.objects.create(
        user=user,
        prod_cat=prod_cat,
        asset_name=name,
        is_pool=pool,
        capacity_per_machine=cpm or Decimal("100.00"),
        total_machines_in_pool=3 if pool else 1,
        unit="Kg",
    )


class MachineryModelTest(TestCase):
    def setUp(self):
        self.user = make_user("mach_user@example.com", "mach_user")
        self.cat = make_product_category(self.user)

    def test_single_machine_capacity(self):
        machine = make_machinery(self.user, self.cat, cpm=Decimal("200.00"))
        self.assertEqual(machine.daily_capacity, Decimal("200.00"))

    def test_pool_machine_capacity_auto_calculated(self):
        pool = make_machinery(
            self.user, self.cat, name="Pool Machine", pool=True, cpm=Decimal("50.00"),
        )
        # daily_capacity = capacity_per_machine * total_machines_in_pool = 50 * 3 = 150
        self.assertEqual(pool.daily_capacity, Decimal("150.00"))

    def test_pool_info_property(self):
        pool = make_machinery(self.user, self.cat, name="Pool 2", pool=True, cpm=Decimal("10.00"))
        info = pool.get_pool_info
        self.assertTrue(info["is_pool"])
        self.assertEqual(info["total_machines"], 3)
        self.assertEqual(info["capacity_per_machine"], Decimal("10.00"))

    def test_non_pool_info_property(self):
        machine = make_machinery(self.user, self.cat, name="Single", pool=False, cpm=Decimal("80.00"))
        info = machine.get_pool_info
        self.assertFalse(info["is_pool"])
        self.assertEqual(info["total_capacity"], Decimal("80.00"))

    def test_machinery_str_pool(self):
        pool = make_machinery(self.user, self.cat, name="Press Pool", pool=True, cpm=Decimal("5.00"))
        self.assertIn("Pool", str(pool))
        self.assertIn("3 machines", str(pool))

    def test_machinery_str_single(self):
        machine = make_machinery(self.user, self.cat, name="Drill")
        self.assertEqual(str(machine), "Drill")

    def test_working_hours_default(self):
        machine = make_machinery(self.user, self.cat, name="Grinder")
        self.assertEqual(machine.working_hours_per_day, Decimal("8.00"))


class ProductionPlanModelTest(TestCase):
    def setUp(self):
        self.user = make_user("plan_user@example.com", "plan_user")

    def test_production_plan_creation_defaults(self):
        plan = Production_Plan.objects.create(
            user=self.user,
            plan_name="Batch 001",
            capacity=Decimal("500.00"),
            unit="Kg",
        )
        self.assertEqual(plan.action, "Pending")
        self.assertEqual(plan.bom_cal, "Capacity")
        self.assertEqual(plan.prod_type, "Made-to-Order")
        self.assertFalse(plan.is_scheduled)

    def test_production_plan_uuid_pk(self):
        plan = Production_Plan.objects.create(
            user=self.user, capacity=Decimal("100.00"),
        )
        self.assertIsNotNone(plan.plan_id)

    def test_production_plan_scheduling_metadata_default(self):
        plan = Production_Plan.objects.create(
            user=self.user, capacity=Decimal("50.00"),
        )
        self.assertEqual(plan.scheduling_metadata, {})

    def test_production_plan_made_to_stock(self):
        plan = Production_Plan.objects.create(
            user=self.user,
            capacity=Decimal("200.00"),
            prod_type="Made-to-Stock",
        )
        self.assertEqual(plan.prod_type, "Made-to-Stock")


class MaintenanceRuleModelTest(TestCase):
    def setUp(self):
        self.user = make_user("maint_user@example.com", "maint_user")
        self.cat = make_product_category(self.user, slug="maint-cat")
        self.machine = make_machinery(self.user, self.cat, name="Compressor")

    def test_maintenance_rule_defaults(self):
        rule = MaintenanceRule.objects.create(
            user=self.user,
            machinery=self.machine,
            rule_name="Quarterly Lubrication",
        )
        self.assertTrue(rule.is_active)
        self.assertTrue(rule.is_recurring)
        self.assertEqual(rule.recurrence_type, "months")
        self.assertEqual(rule.recurrence_interval, Decimal("3.00"))
        self.assertEqual(rule.maintenance_type, "Preventive")

    def test_maintenance_rule_str(self):
        rule = MaintenanceRule.objects.create(
            user=self.user,
            machinery=self.machine,
            rule_name="Annual Inspection",
        )
        self.assertIn("Annual Inspection", str(rule))

    def test_maintenance_rule_disabled(self):
        rule = MaintenanceRule.objects.create(
            user=self.user,
            machinery=self.machine,
            rule_name="Disabled Rule",
            is_active=False,
        )
        self.assertFalse(rule.is_active)

    def test_usage_based_disabled_by_default(self):
        rule = MaintenanceRule.objects.create(
            user=self.user,
            machinery=self.machine,
            rule_name="Usage Rule",
        )
        self.assertFalse(rule.usage_based_enabled)


class AgentDecisionLogModelTest(TestCase):
    def setUp(self):
        self.user = make_user("agent_log_user@example.com", "agent_log_user")

    def test_agent_decision_log_creation(self):
        log = AgentDecisionLog.objects.create(
            user=self.user,
            trigger="test_trigger",
            agent="production",
        )
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.trigger, "test_trigger")
        self.assertIsNotNone(log.created)

    def test_agent_decision_log_append_only_pattern(self):
        log1 = AgentDecisionLog.objects.create(
            user=self.user, trigger="t1", agent="production",
        )
        log2 = AgentDecisionLog.objects.create(
            user=self.user, trigger="t2", agent="procurement",
        )
        self.assertNotEqual(log1.pk, log2.pk)
        self.assertEqual(AgentDecisionLog.objects.filter(user=self.user).count(), 2)
