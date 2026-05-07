from .models import Usersignup
from functools import wraps
from django.shortcuts import redirect
from django.contrib import messages

def get_effective_user(request_user):
    """
    Returns the effective user for data queries:
    - If Parent: returns the user themselves
    - If Employee/Admin: returns their parent_user
    
    This ensures employees see their parent's data
    """
    if not request_user or not request_user.is_authenticated:
        return None

    if request_user.user_type == 'Parent':
        return request_user
    elif request_user.user_type in ['Employee', 'Admin'] and request_user.parent_user:
        return request_user.parent_user
    else:
        # Fallback to request user if no parent found
        return request_user


def require_app_access(app_name):
    """
    Decorator to check if user has access to a specific app (Rise, Flow, or Spout)
    """
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            
            # Parent users have access to all apps
            if user.user_type == 'Parent':
                return view_func(request, *args, **kwargs)
            
            # Check if user has access to the app
            if not user.has_app_access(app_name):
                messages.error(request, f"You don't have access to this app ({app_name}).")
                return redirect('index-suite-2')
            
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator
    

    