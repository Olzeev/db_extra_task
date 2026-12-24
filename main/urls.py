"""
URL configuration for app project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path
from main import views

urlpatterns = [
    path('', views.index, name='index'),
    path('admin-main/<int:field_id>/', views.admin_main, name='admin_main'), 
    path('admin-main/<int:field_id>/requirements/', views.admin_requirements, name='admin_requirements'),
    path('admin-main/<int:field_id>/requirements/<int:requirement_id>/assign/', views.admin_assign_shift, name='admin_assign_requirement'),
    path('admin-main/<int:field_id>/assign-shift/', views.admin_assign_shift, name='admin_assign_shift'),
    path('admin-main/<int:field_id>/shift/<int:shift_id>/', views.admin_shift_card, name='admin_shift_card'),
    path('admin-main/<int:field_id>/shift/<int:shift_id>/edit/', views.admin_assign_shift, name='admin_edit_shift'),
    path('admin-main/<int:field_id>/shift/<int:shift_id>/delete/', views.admin_delete_shift, name='admin_delete_shift'),
    path('admin-main/<int:field_id>/assign-absence/', views.admin_assign_absence, name='admin_assign_absence'),
    path('admin-main/<int:field_id>/absence/<int:absence_id>/', views.admin_absence_card, name='admin_absence_card'),
    path('admin-main/<int:field_id>/absence/<int:absence_id>/edit/', views.admin_assign_absence, name='admin_edit_absence'),
    path('admin-main/<int:field_id>/absence/<int:absence_id>/delete/', views.admin_delete_absence, name='admin_delete_absence'),
    path('admin-employees-list/<int:field_id>/', views.admin_employees_list, name='admin_employees_list'), 
    path('employees/', views.admin_employees_list, name='admin_all_employees'),
    path('staffing-plan/', views.admin_staffing_plan, name='admin_staffing_plan'),
    path('admin-hire-employee/', views.admin_hire_employee, name='admin_hire_employee'), 
    path('admin-hire-employee/<int:employee_id>/', views.admin_hire_employee, name='admin_rehire_employee'),
    path('admin-employee-card/<int:employee_id>', views.admin_employee_card, name='admin-employee-card'), 
    path('admin-employee-card/<int:employee_id>/edit/', views.admin_edit_employee, name='admin_edit_employee'),
    path('admin-position-card/<int:position_id>', views.admin_position_card, name='admin-position-card'), 
    path('admin-employee-transfer/<int:employee_id>', views.admin_employee_transfer, name='admin-employee-transfer'),
    path('admin-employee-dismiss/<int:employee_id>/<int:employment_id>/', views.admin_employee_dismiss, name='admin-employee-dismiss'),
]
