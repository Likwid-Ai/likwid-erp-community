from django.contrib import messages
from django.http import HttpResponseForbidden


class AppAccessMiddleware:
    """
    Enforce app-level access for authenticated sub-users.
    Parents retain full access.
    """

    APP_MODULE_TO_NAME = {
        "rise.views": "Rise",
        "flow.views": "Flow",
        "spout.views": "Spout",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return None

        # Parent users always have full access.
        if getattr(user, "user_type", None) == "Parent":
            return None

        view_module = getattr(view_func, "__module__", "")
        required_app = self.APP_MODULE_TO_NAME.get(view_module)
        if not required_app:
            return None

        if not user.has_app_access(required_app):
            return HttpResponseForbidden(
                f"Access denied: you do not have access to {required_app}. "
                f"Your current access: {user.get_app_access_display()}."
            )

        return None
