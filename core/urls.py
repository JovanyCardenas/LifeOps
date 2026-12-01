from django.urls import path
from . import views, inventory_views, inventory_api, inventory_token_views
from . import recipe_api, recipe_views

from . import connected_api, connected_views, planning_views

urlpatterns=[
 path("finance/<str:section>/<int:pk>/record/", planning_views.finance_event, name="finance_event"),
 path("activity/", connected_views.activity_page, name="connected_activity"),
 path("api/connection/", connected_api.connection_info, name="connected_info"),
 path("api/sections/<str:section>/", connected_api.read_records, name="connected_list"),
 path("api/sections/<str:section>/<int:pk>/history/", connected_api.record_history, name="connected_history"),
 path("api/sections/<str:section>/<int:pk>/", connected_api.read_records, name="connected_detail"),
 path("api/sections/<str:section>/changes/", connected_api.write_record, name="connected_write"),
 path("recipes/", recipe_views.recipe_list, name="recipe_list"),
 path("recipes/add/", recipe_views.recipe_editor, name="recipe_add"),
 path("recipes/<int:pk>/", recipe_views.recipe_detail, name="recipe_detail"),
 path("recipes/<int:pk>/edit/", recipe_views.recipe_editor, name="recipe_edit"),
 path("api/recipes/", recipe_api.recipe_read, name="recipe_api_list"),
 path("api/recipes/<int:pk>/", recipe_api.recipe_read, name="recipe_api_detail"),
 path("api/recipes/changes/", recipe_api.recipe_write, name="recipe_api_write"),
 path('',views.landing,name='landing'),
 path('demo/',views.demo_login,name='demo_login'),
 path('signup/',views.signup,name='signup'),
 path('profile/',views.profile_settings,name='profile_settings'),
 path('dashboard/',views.dashboard,name='dashboard'),
 path('dashboard/settings/',views.dashboard_settings,name='dashboard_settings'),
 path('messages/',views.messages_page,name='messages_page'),

 path("inventory/add/", inventory_views.InventoryEditor.as_view()),
 path("inventory/<int:pk>/edit/", inventory_views.InventoryEditor.as_view()),
 path("inventory/<int:pk>/delete/", inventory_views.archive_item),
 path("inventory/activity/", inventory_views.inventory_activity,name="inventory_activity"),
 path("inventory/activity/<int:pk>/undo/",inventory_views.undo_inventory_change, name="inventory_undo"),

 path("api/inventory/", inventory_api.inventory_list, name="inventory_api_list"),

 path(
  "api/inventory/changes/",
  inventory_api.inventory_write,
  name="inventory_api_write",
 ),

 path(
  "profile/inventory-access/",
  inventory_token_views.inventory_tokens,
  name="inventory_tokens",
 ),
 path(
  "profile/inventory-access/<int:pk>/revoke/",
  inventory_token_views.revoke_inventory_token,
  name="inventory_token_revoke",
 ),

 path(
  "profile/inventory-access/<int:pk>/permissions/",
  inventory_token_views.update_inventory_token_permissions,
  name="inventory_token_permissions",
 ),

 path('<str:module>/',views.ModuleListView.as_view(),name='module_list'),
 path('<str:module>/add/',views.ModuleCreateView.as_view(),name='module_add'),
 path('<str:module>/<int:pk>/edit/',views.ModuleUpdateView.as_view(),name='module_edit'),
 path('<str:module>/<int:pk>/delete/',views.ModuleDeleteView.as_view(),name='module_delete'),
]
