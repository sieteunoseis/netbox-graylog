from netbox.api.routers import NetBoxRouter

from .views import GraylogSidecarViewSet

router = NetBoxRouter()
router.register("sidecars", GraylogSidecarViewSet)
urlpatterns = router.urls
