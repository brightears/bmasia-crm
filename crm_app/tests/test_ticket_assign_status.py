"""Assigning a ticket moves New to Assigned and leaves every other status alone. Invented data."""
import pytest
from rest_framework.test import APIClient

from crm_app.models import Company, Ticket, User

LATER = ['in_progress', 'pending', 'resolved', 'closed']


@pytest.fixture
def people(db):
    admin = User.objects.create_user(username='assign-admin', password='test-only-password', role='Admin', is_staff=True)
    tech = User.objects.create_user(username='assign-tech', password='test-only-password', role='Tech')
    return admin, tech


def assign(admin, user, **fields):
    company, _ = Company.objects.get_or_create(name='Assign Test Hotel')
    ticket = Ticket.objects.create(company=company, subject='No music', description='Quiet lobby', **fields)
    before = (ticket.resolved_at, ticket.closed_at)
    client = APIClient()
    client.force_authenticate(admin)
    response = client.post(f'/api/v1/tickets/{ticket.pk}/assign/', {'user_id': user and str(user.pk)}, format='json')
    assert response.status_code == 200, response.content
    ticket.refresh_from_db()
    assert response.json()['status'] == ticket.status
    assert (ticket.resolved_at, ticket.closed_at) == before
    return ticket


def test_assigning_a_new_ticket_makes_it_assigned(people):
    admin, tech = people
    ticket = assign(admin, tech, status='new')
    assert (ticket.status, ticket.assigned_to, ticket.assigned_team) == ('assigned', tech, 'Tech')


@pytest.mark.parametrize('status', LATER)
def test_assigning_keeps_the_status_of_a_ticket_already_worked_on(people, status):
    admin, tech = people
    ticket = assign(admin, tech, status=status)
    assert (ticket.status, ticket.assigned_to) == (status, tech)


def test_taking_the_person_off_an_assigned_ticket_makes_it_new_again(people):
    admin, tech = people
    ticket = assign(admin, None, status='assigned', assigned_to=tech)
    assert (ticket.status, ticket.assigned_to) == ('new', None)


@pytest.mark.parametrize('status', LATER)
def test_taking_the_person_off_keeps_the_status_of_a_ticket_already_worked_on(people, status):
    admin, tech = people
    ticket = assign(admin, None, status=status, assigned_to=tech)
    assert (ticket.status, ticket.assigned_to) == (status, None)
