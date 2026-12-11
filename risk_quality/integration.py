from types import MethodType
from django.urls import path, reverse


def install():
    from riskproject.admin_site import risk_admin_site as site
    if getattr(site, '_risk_quality_installed', False):
        return
    original_urls = site.get_urls

    def urls(self):
        from .views import audit_view
        return [path('kualitas-risiko/', self.admin_view(lambda request: audit_view(request, self)), name='risk_quality')] + original_urls()

    site.get_urls = MethodType(urls, site)
    if hasattr(site, '_sidebar_sections'):
        original_sidebar = site._sidebar_sections

        def sidebar(self, request):
            result = list(original_sidebar(request))
            if request.user.is_active and request.user.is_staff and request.user.is_superuser:
                result.insert(0, {'level': 'Penguatan Risiko', 'groups': [{'title': 'Kualitas Data', 'items': [
                    {'label': 'Kualitas Manajemen Risiko', 'url': reverse(self.name + ':risk_quality')},
                ]}]})
            return result
        site._sidebar_sections = MethodType(sidebar, site)
    site._risk_quality_installed = True
