from types import MethodType
from django.urls import path,reverse
from .views import information_view

def install():
    from riskproject.admin_site import risk_admin_site as site
    if getattr(site,'_prisma_information_installed',False):return
    original_urls=site.get_urls
    def urls(self):
        def view(request):return information_view(request,self)
        return [path('tentang-prisma/',self.admin_view(view),name='prisma_information')]+original_urls()
    site.get_urls=MethodType(urls,site)
    if hasattr(site,'_sidebar_sections'):
        original=site._sidebar_sections
        def sidebar(self,request):
            result=list(original(request))
            if request.user.is_active and request.user.is_staff:
                items=[{'label':'Tentang PRISMA','url':reverse(self.name+':prisma_information')}]
                if request.user.is_superuser:
                    items.append({'label':'Tautan modul ke PI dan IK','url':reverse(self.name+':prisma_information_moduledocumentlink_changelist')})
                result.insert(0,{'level':'Informasi','groups':[{'title':'PRISMA','items':items}]})
            return result
        site._sidebar_sections=MethodType(sidebar,site)
    site._prisma_information_installed=True
