from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.http import HttpRequest, HttpResponseForbidden
from django.test import TestCase, override_settings
from django.utils import timezone

from core.backends import Emailbackend
from core.middleware import AppAccessMiddleware
from core.models import (
    AgentSettings,
    Company_Details,
    Role,
    Subscription,
)

User = get_user_model()


def make_user(email, username, user_type="Parent", password="testpass123", **kwargs):
    u = User(email=email, username=username, user_type=user_type, **kwargs)
    u.set_password(password)
    u.is_active = True
    u.save()
    return u


class UsersignupModelTest(TestCase):
    def setUp(self):
        self.parent = make_user("parent@example.com", "parent_user")

    def test_create_parent_user(self):
        self.assertEqual(self.parent.email, "parent@example.com")
        self.assertEqual(self.parent.user_type, "Parent")
        self.assertTrue(self.parent.check_password("testpass123"))

    def test_full_name_property(self):
        self.parent.first_name = "Alice"
        self.parent.last_name = "Smith"
        self.assertEqual(self.parent.full_name, "Alice Smith")

    def test_sub_user_hierarchy(self):
        sub = make_user("sub@example.com", "sub_user", user_type="Employee",
                        parent_user=self.parent)
        self.assertIn(sub, self.parent.get_all_sub_users())
        self.assertTrue(sub.is_sub_user())
        self.assertEqual(sub.get_parent(), self.parent)
        self.assertEqual(sub.get_root_parent(), self.parent)

    def test_get_all_sub_users_recursive(self):
        child = make_user("child@example.com", "child_user", user_type="Employee",
                          parent_user=self.parent)
        grandchild = make_user("grand@example.com", "grand_user", user_type="Employee",
                               parent_user=child)
        all_subs = self.parent.get_all_sub_users_recursive()
        self.assertIn(child, all_subs)
        self.assertIn(grandchild, all_subs)

    def test_root_parent_from_deep_hierarchy(self):
        child = make_user("c1@example.com", "c1", user_type="Employee", parent_user=self.parent)
        grand = make_user("c2@example.com", "c2", user_type="Employee", parent_user=child)
        self.assertEqual(grand.get_root_parent(), self.parent)

    def test_add_sub_user(self):
        sub = make_user("sub2@example.com", "sub2_user", user_type="Employee")
        result = self.parent.add_sub_user(sub)
        sub.refresh_from_db()
        self.assertIsNotNone(result)
        self.assertEqual(sub.parent_user, self.parent)

    def test_can_manage_user(self):
        child = make_user("c3@example.com", "c3", user_type="Employee", parent_user=self.parent)
        self.assertTrue(self.parent.can_manage_user(child))

    def test_sub_user_count(self):
        make_user("s1@example.com", "s1", user_type="Employee", parent_user=self.parent)
        make_user("s2@example.com", "s2", user_type="Employee", parent_user=self.parent)
        self.assertEqual(self.parent.sub_user_count(), 2)

    def test_app_access_list_comma_string(self):
        self.parent.app_access = "Rise,Flow"
        self.assertEqual(sorted(self.parent.app_access_list), ["Flow", "Rise"])

    def test_has_app_access_parent_always_true(self):
        self.parent.app_access = ""
        self.assertTrue(self.parent.has_app_access("Flow"))
        self.assertTrue(self.parent.has_app_access("Rise"))

    def test_has_app_access_sub_user_specific(self):
        sub = make_user("sub3@example.com", "sub3", user_type="Employee",
                        app_access="Flow", parent_user=self.parent)
        self.assertTrue(sub.has_app_access("Flow"))
        self.assertFalse(sub.has_app_access("Rise"))
        self.assertFalse(sub.has_app_access("Spout"))

    def test_has_app_access_all(self):
        sub = make_user("sub4@example.com", "sub4", user_type="Employee",
                        app_access="All", parent_user=self.parent)
        self.assertTrue(sub.has_app_access("Flow"))
        self.assertTrue(sub.has_app_access("Rise"))
        self.assertTrue(sub.has_app_access("Spout"))

    def test_app_access_list_empty(self):
        self.parent.app_access = ""
        self.assertEqual(self.parent.app_access_list, [])
        self.assertEqual(self.parent.get_app_access_display(), "None")

    def test_get_app_access_display_all(self):
        self.parent.app_access = "All"
        self.assertEqual(self.parent.get_app_access_display(), "All")

    def test_can_delete_only_parent(self):
        sub = make_user("sub5@example.com", "sub5", user_type="Employee")
        self.assertTrue(self.parent.can_delete())
        self.assertFalse(sub.can_delete())


class RoleModelTest(TestCase):
    def test_role_creation(self):
        role = Role.objects.create(name="Manager", access_flow=True, access_rise=True)
        self.assertEqual(str(role), "Manager")
        self.assertTrue(role.access_flow)
        self.assertFalse(role.access_spout)

    def test_role_unique_name(self):
        Role.objects.create(name="Unique")
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Role.objects.create(name="Unique")


class EmailBackendTest(TestCase):
    def setUp(self):
        self.user = make_user("auth@example.com", "authuser")

    def test_correct_credentials_authenticate(self):
        user = authenticate(email="auth@example.com", password="testpass123")
        self.assertIsNotNone(user)
        self.assertEqual(user.email, "auth@example.com")

    def test_wrong_password_fails(self):
        user = authenticate(email="auth@example.com", password="wrongpass")
        self.assertIsNone(user)

    def test_nonexistent_email_fails(self):
        user = authenticate(email="nobody@example.com", password="testpass123")
        self.assertIsNone(user)

    def test_inactive_user_not_authenticated(self):
        self.user.is_active = False
        self.user.save()
        user = authenticate(email="auth@example.com", password="testpass123")
        self.assertIsNone(user)


class AppAccessMiddlewareTest(TestCase):
    def _get_middleware(self):
        return AppAccessMiddleware(get_response=lambda r: None)

    def _make_request(self, user):
        request = HttpRequest()
        request.user = user
        return request

    def _make_view(self, module):
        def view(request): pass
        view.__module__ = module
        return view

    def test_parent_user_always_allowed(self):
        parent = make_user("mw_parent@example.com", "mw_parent")
        mw = self._get_middleware()
        view = self._make_view("flow.views")
        result = mw.process_view(self._make_request(parent), view, [], {})
        self.assertIsNone(result)

    def test_sub_user_with_access_allowed(self):
        sub = make_user("mw_sub@example.com", "mw_sub", user_type="Employee", app_access="Flow")
        mw = self._get_middleware()
        view = self._make_view("flow.views")
        result = mw.process_view(self._make_request(sub), view, [], {})
        self.assertIsNone(result)

    def test_sub_user_without_access_gets_403(self):
        sub = make_user("mw_sub2@example.com", "mw_sub2", user_type="Employee", app_access="Rise")
        mw = self._get_middleware()
        view = self._make_view("flow.views")
        result = mw.process_view(self._make_request(sub), view, [], {})
        self.assertIsInstance(result, HttpResponseForbidden)

    def test_rise_module_key_matches(self):
        sub = make_user("mw_sub3@example.com", "mw_sub3", user_type="Employee", app_access="Rise")
        mw = self._get_middleware()
        view = self._make_view("rise.views")
        result = mw.process_view(self._make_request(sub), view, [], {})
        self.assertIsNone(result)

    def test_unauthenticated_user_passes_through(self):
        request = HttpRequest()
        request.user = None
        mw = self._get_middleware()
        result = mw.process_view(request, self._make_view("flow.views"), [], {})
        self.assertIsNone(result)

    def test_unknown_module_passes_through(self):
        sub = make_user("mw_sub4@example.com", "mw_sub4", user_type="Employee", app_access="")
        mw = self._get_middleware()
        view = self._make_view("django.contrib.admin.views")
        result = mw.process_view(self._make_request(sub), view, [], {})
        self.assertIsNone(result)


class SubscriptionModelTest(TestCase):
    def setUp(self):
        self.parent = make_user("sub_owner@example.com", "sub_owner")

    def test_active_subscription(self):
        sub = Subscription.objects.create(
            user=self.parent,
            status="active",
            end_date=timezone.now() + timedelta(days=30),
        )
        self.assertTrue(sub.is_active())
        self.assertGreater(sub.days_remaining(), 0)

    def test_expired_subscription(self):
        sub = Subscription.objects.create(
            user=self.parent,
            status="active",
            end_date=timezone.now() - timedelta(days=1),
        )
        self.assertFalse(sub.is_active())
        self.assertEqual(sub.days_remaining(), 0)

    def test_non_active_status(self):
        sub = Subscription.objects.create(
            user=self.parent,
            status="cancelled",
            end_date=timezone.now() + timedelta(days=10),
        )
        self.assertFalse(sub.is_active())

    def test_total_amount_calculated_on_save(self):
        sub = Subscription(
            user=self.parent,
            status="active",
            payment_frequency="monthly",
            price_per_user_monthly=999,
        )
        sub.save()
        self.assertGreater(sub.total_amount, 0)


class AgentSettingsModelTest(TestCase):
    def test_defaults_are_off(self):
        user = make_user("agent@example.com", "agentuser")
        settings = AgentSettings.objects.create(user=user)
        self.assertFalse(settings.production_agent_enabled)
        self.assertFalse(settings.procurement_agent_enabled)
        self.assertEqual(settings.sfg_sourcing_mode, "always_ask")
        self.assertEqual(settings.production_sequencing_mode, "priority")
