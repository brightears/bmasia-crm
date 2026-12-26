from rest_framework import permissions
from django.db.models import Q


class PersonSignedInToWebsite(permissions.BasePermission):
    """The request comes from a person signed in to the website (JWT or session).

    API tokens are refused, and so are agent accounts named in the agent policy
    or in AGENT_INBOX_AGENT_USERNAMES. Used for user-management writes, which
    decide who can sign in and with which role.
    """

    message = 'User management needs a website sign-in by a person; API tokens are not accepted here.'

    def has_permission(self, request, view):
        from crm_app.auth_observability import JWT, SESSION, auth_method

        if auth_method(request) not in (JWT, SESSION):
            return False
        from agent_inbox.policy import is_agent_by_name
        return not is_agent_by_name(request.user)


class CommercialDocumentPreviewPermission(permissions.BasePermission):
    """Match existing document-read access while rejecting inactive users.

    Preview must not be broader than the authenticated PDF endpoints, but it
    must not leave an already-authorized CRM user with a broken Preview button
    either.  Document-family role policy can be tightened centrally later when
    the existing download endpoints receive the same policy.
    """

    def has_permission(self, request, view):
        user = request.user
        if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
            return False
        return True


FINANCE_ROLES = ('Finance', 'Admin')
SALES_ROLES = ('Sales', 'Admin')
TECH_ROLES = ('Tech', 'Admin')
ADMIN_ROLES = ('Admin',)
OWNER_ROLE = 'Owner'  # sales totals only; see crm_app/read_only_role.py


class HasRole(permissions.BasePermission):
    """A signed-in, active user whose ``role`` is in ``roles``; with ``staff_too``, staff as well.

    The role decides, not ``is_superuser``: an account made with ``createsuperuser`` gets the
    default role and sees a role's pages once someone gives it that role.
    """

    roles = ()
    staff_too = False
    message = 'This needs a different role.'

    def has_permission(self, request, view):
        user = request.user
        if not (getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False)):
            return False
        return getattr(user, 'role', None) in self.roles or bool(self.staff_too and getattr(user, 'is_staff', False))


class IsFinanceOrAdmin(HasRole):
    """Finance reports and the QuickBooks export: signed-in, active Finance or Admin users.

    The frontend shows these pages to the same two roles (``finance-reports`` in
    ``bmasia-crm-frontend/src/utils/access.ts``).
    """

    roles = FINANCE_ROLES
    message = 'Finance reports are available to the Finance and Admin roles.'


class IsSalesOrAdmin(HasRole):
    roles = SALES_ROLES
    message = 'This is available to the Sales and Admin roles.'


class CanReadSales(HasRole):
    """The Sales page. Sales users get their own deals there, as on the Opportunities page."""

    roles = ('Admin', 'Sales', 'Finance')
    message = 'The sales overview is available to the Sales, Finance, Admin and Owner roles.'


class CanReadSalesTotals(CanReadSales):
    """The sales overview without its deal lists: an owner gets the totals (``build_owner_totals``)."""

    roles = (*CanReadSales.roles, OWNER_ROLE)


class IsAdminRole(HasRole):
    roles = ADMIN_ROLES
    message = 'This is available to the Admin role.'


class IsTechAdminOrStaff(HasRole):
    roles = TECH_ROLES
    staff_too = True
    message = 'This is available to the Tech and Admin roles and to staff.'


class IsAdminOrStaff(HasRole):
    roles = ADMIN_ROLES
    staff_too = True
    message = 'This is available to the Admin role and to staff.'


class RoleBasedPermission(permissions.BasePermission):
    """
    Custom permission class that checks user roles and field-level permissions
    """
    
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        
        # Admin users have full access
        if request.user.role == 'Admin':
            return True
        
        # Define role-based access for different views
        view_permissions = {
            'CompanyViewSet': ['Sales', 'Finance', 'Tech', 'Music', 'Admin'],
            'ContactViewSet': ['Sales', 'Finance', 'Tech', 'Music', 'Admin'],
            'NoteViewSet': ['Sales', 'Finance', 'Tech', 'Music', 'Admin'],
            'TaskViewSet': ['Sales', 'Finance', 'Tech', 'Music', 'Admin'],
            'OpportunityViewSet': ['Sales', 'Admin'],
            'OpportunityActivityViewSet': ['Sales', 'Admin'],
            'ContractViewSet': ['Finance', 'Admin'],
            'InvoiceViewSet': ['Finance', 'Admin'],
            'AuditLogViewSet': ['Admin'],
        }
        
        view_name = view.__class__.__name__
        allowed_roles = view_permissions.get(view_name, [])
        
        return request.user.role in allowed_roles
    
    def has_object_permission(self, request, view, obj):
        if not request.user.is_authenticated:
            return False
        
        # Admin users have full access
        if request.user.role == 'Admin':
            return True
        
        # Sales users can only access their own opportunities
        if view.__class__.__name__ in ['OpportunityViewSet', 'OpportunityActivityViewSet']:
            if request.user.role == 'Sales':
                if hasattr(obj, 'owner'):
                    return obj.owner == request.user
                elif hasattr(obj, 'opportunity'):
                    return obj.opportunity.owner == request.user
        
        # Finance users have full access to contracts and invoices
        if view.__class__.__name__ in ['ContractViewSet', 'InvoiceViewSet']:
            return request.user.role == 'Finance'
        
        # For other objects, check general role permissions
        return self.has_permission(request, view)


class IsOwnerOrReadOnly(permissions.BasePermission):
    """
    Custom permission to only allow owners of an object to edit it.
    """
    
    def has_object_permission(self, request, view, obj):
        # Read permissions are allowed to any request,
        # so we'll always allow GET, HEAD or OPTIONS requests.
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Write permissions are only allowed to the owner of the object.
        if hasattr(obj, 'owner'):
            return obj.owner == request.user
        elif hasattr(obj, 'author'):
            return obj.author == request.user
        elif hasattr(obj, 'assigned_to'):
            return obj.assigned_to == request.user
        elif hasattr(obj, 'created_by'):
            return obj.created_by == request.user
        
        return False


class DepartmentPermission(permissions.BasePermission):
    """
    Permission class that restricts access based on department/role
    """
    
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        
        # Define department-specific restrictions
        department_restrictions = {
            'Sales': {
                'read': ['Company', 'Contact', 'Note', 'Task', 'Opportunity', 'OpportunityActivity'],
                'write': ['Company', 'Contact', 'Note', 'Task', 'Opportunity', 'OpportunityActivity'],
                'delete': ['Note', 'Task', 'OpportunityActivity']
            },
            'Finance': {
                'read': ['Company', 'Contact', 'Contract', 'Invoice', 'Opportunity'],
                'write': ['Contract', 'Invoice'],
                'delete': ['Invoice']
            },
            'Tech': {
                'read': ['Company', 'Contact', 'Note', 'Task'],
                'write': ['Note', 'Task'],
                'delete': ['Note', 'Task']
            },
            'Music': {
                'read': ['Company', 'Contact', 'Note', 'Task'],
                'write': ['Note', 'Task'],
                'delete': ['Note', 'Task']
            },
            'Admin': {
                'read': '*',
                'write': '*',
                'delete': '*'
            }
        }
        
        user_role = request.user.role
        if user_role not in department_restrictions:
            return False
        
        permissions_for_role = department_restrictions[user_role]
        
        # Extract model name from view
        model_name = getattr(view, 'model', None)
        if model_name:
            model_name = model_name.__name__
        else:
            # Try to extract from viewset name
            view_name = view.__class__.__name__
            model_name = view_name.replace('ViewSet', '')
        
        # Check permissions based on HTTP method
        if request.method in ['GET', 'HEAD', 'OPTIONS']:
            allowed_models = permissions_for_role.get('read', [])
        elif request.method in ['POST', 'PUT', 'PATCH']:
            allowed_models = permissions_for_role.get('write', [])
        elif request.method == 'DELETE':
            allowed_models = permissions_for_role.get('delete', [])
        else:
            return False
        
        # Admin has access to everything
        if allowed_models == '*':
            return True
        
        return model_name in allowed_models


class ReadOnlyForNonOwner(permissions.BasePermission):
    """
    Permission that allows read-only access for non-owners
    """
    
    def has_object_permission(self, request, view, obj):
        # Admin always has full access
        if request.user.role == 'Admin':
            return True
        
        # Read permissions for everyone with basic access
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Write permissions only for owners
        owner_fields = ['owner', 'author', 'assigned_to', 'created_by']
        for field in owner_fields:
            if hasattr(obj, field):
                owner = getattr(obj, field)
                if owner == request.user:
                    return True
        
        return False


class TaskAssigneePermission(permissions.BasePermission):
    """
    Custom permission for task management - assignees can edit their tasks
    """
    
    def has_object_permission(self, request, view, obj):
        # Admin has full access
        if request.user.role == 'Admin':
            return True
        
        # Read access for anyone in the system
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Write access for assignee, creator, or same department
        if hasattr(obj, 'assigned_to') and obj.assigned_to == request.user:
            return True
        
        if hasattr(obj, 'created_by') and obj.created_by == request.user:
            return True
        
        if hasattr(obj, 'department') and obj.department == request.user.role:
            return True
        
        return False


class CompanyAccessPermission(permissions.BasePermission):
    """
    Permission for company access based on opportunities owned
    """
    
    def has_object_permission(self, request, view, obj):
        # Admin has full access
        if request.user.role == 'Admin':
            return True
        
        # Read access for all authenticated users
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Sales users can edit companies they have opportunities for
        if request.user.role == 'Sales':
            return obj.opportunities.filter(owner=request.user).exists()
        
        # Finance users can edit companies with contracts
        if request.user.role == 'Finance':
            return obj.contracts.exists()
        
        # Tech and Music can edit if they have tasks for this company
        if request.user.role in ['Tech', 'Music']:
            return obj.tasks.filter(
                Q(assigned_to=request.user) | Q(department=request.user.role)
            ).exists()
        
        return False
