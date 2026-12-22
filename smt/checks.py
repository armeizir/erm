from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security, deploy=True)
def approval_shared_cache(app_configs, **kwargs):
    backend=settings.CACHES['default']['BACKEND']
    if backend in {'django.core.cache.backends.locmem.LocMemCache',
                   'django.core.cache.backends.dummy.DummyCache'}:
        return [Error('SMT login intent requires a shared cache across all workers.',
                      hint='Use the existing DatabaseCache prisma_cache; run createcachetable.',
                      id='smt.E014')]
    return []
