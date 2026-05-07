from django.contrib import admin
from django.urls import path, include

from flow import urls as flow_urls
from rise import urls as rise_urls
from spout import urls as spout_urls

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include(flow_urls)),
    path('', include(spout_urls)),
    path('', include(rise_urls)),
]
