import React from 'react';
import { Routes, Route, Navigate, Outlet, useLocation, useParams } from 'react-router-dom';
import { Box, Container, CircularProgress, Typography } from '@mui/material';
import { useAuth } from './contexts/AuthContext';
import Layout from './components/Layout';
import { useBeatBreezeAvailable, useCaseRoutingAvailable } from './components/navigation';
import ApiService from './services/api';
import { getBeatBreezeStatus } from './services/beatBreeze';
import ProtectedRoute from './components/ProtectedRoute';
import NoRoleNotice from './components/NoRoleNotice';
import { canOpenModule, hasNoRole, homePath } from './utils/access';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';
import Companies from './pages/Companies';
import CompanyDetail from './pages/CompanyDetail';
import BeatBreeze from './pages/BeatBreeze';
import SalesOverview from './pages/SalesOverview';
import SalesDeals from './pages/SalesDeals';
import Opportunities from './pages/Opportunities';
import OpportunityDetail from './pages/OpportunityDetail';
import Tasks from './pages/Tasks';
import Contracts from './pages/Contracts';
import ContractDetail from './pages/ContractDetail';
import Renewals from './pages/Renewals';
import Invoices from './pages/Invoices';
import Contacts from './pages/Contacts';
import Quotes from './pages/Quotes';
import QuoteDetail from './pages/QuoteDetail';
import SalesTargets from './pages/SalesTargets';
import Campaigns from './pages/Campaigns';
import CampaignCreate from './pages/CampaignCreate';
import CampaignDetail from './pages/CampaignDetail';
import EmailTemplates from './pages/EmailTemplates';
import EmailAutomations from './pages/EmailAutomations';
import SequenceDetail from './pages/SequenceDetail';
import Segments from './pages/Segments';
import SegmentForm from './pages/SegmentForm';
import Tickets from './pages/Tickets';
import TicketDetail from './pages/TicketDetail';
import TicketForm from './pages/TicketForm';
import KnowledgeBase from './pages/KnowledgeBase';
import KnowledgeBaseArticle from './pages/KnowledgeBaseArticle';
import KBArticleNew from './pages/KBArticleNew';
import KBArticleEdit from './pages/KBArticleEdit';
import KBSettings from './pages/KBSettings';
import ZonesUnified from './pages/ZonesUnified';
import ZoneDetail from './pages/ZoneDetail';
import ZoneNew from './pages/ZoneNew';
import ZoneEdit from './pages/ZoneEdit';
import ClientTechDetails from './pages/ClientTechDetails';
import Users from './pages/Users';
import MyProfile from './pages/MyProfile';
import Settings from './pages/Settings';
import CaseRouting from './pages/CaseRouting';
import RevenueDashboard from './pages/RevenueDashboard';
import AccountsReceivable from './pages/AccountsReceivable';
import AccountsPayable from './pages/AccountsPayable';
import ProfitLoss from './pages/ProfitLoss';
import CashFlow from './pages/CashFlow';
import BalanceSheet from './pages/BalanceSheet';
import RevenueAccrual from './pages/RevenueAccrual';
import ContractTemplates from './pages/ContractTemplates';
import ActionCenter from './pages/ActionCenter';
import NeedsFixing from './pages/NeedsFixing';
import ProspectSequences from './pages/ProspectSequences';
import AIEmailDrafts from './pages/AIEmailDrafts';
import WinBack from './pages/WinBack';
import ResearchLeads from './pages/ResearchLeads';
// import LoadingSkeleton from './components/LoadingSkeleton';
import NotFoundPage from './pages/NotFound';
import ReviewQueue from './pages/review/ReviewQueue';

// Old address of the edit page; the company page opens the form itself.
const EditCompanyRedirect: React.FC = () => {
  const { id } = useParams();
  return <Navigate to={`/companies/${id}?edit=true`} replace />;
};

const readCaseRoutingStatus = () => ApiService.getCaseRoutingStatus();

// Protected Layout wrapper component
const ProtectedLayout: React.FC = () => {
  const { isAuthenticated, loading, user } = useAuth();
  useCaseRoutingAvailable(isAuthenticated && canOpenModule(user, 'case-routing'), readCaseRoutingStatus);
  useBeatBreezeAvailable(isAuthenticated && canOpenModule(user, 'beat-breeze'), getBeatBreezeStatus);
  const location = useLocation();

  // Wait until the saved session has been read. Deciding earlier sent every page reload
  // (and every link opened in a new tab) to the sign-in page.
  if (loading) {
    return (
      <Box display="flex" flexDirection="column" justifyContent="center" alignItems="center" minHeight="100vh" gap={2}>
        <CircularProgress size={40} />
        <Typography variant="body1">Initializing BMAsia CRM...</Typography>
      </Box>
    );
  }

  if (!isAuthenticated) {
    // Remember the page that was asked for, so sign-in can return to it.
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return (
    <Layout>
      <Container maxWidth="xl" sx={{ mt: 2, mb: 2 }}>
        {hasNoRole(user) && location.pathname.startsWith('/today') && <NoRoleNotice compact />}
        <Outlet />
      </Container>
    </Layout>
  );
};

function App() {
  const { isAuthenticated, loading, user } = useAuth();

  return (
    <Routes>
      {/* Login Route - Public */}
      <Route path="/login" element={<Login />} />

      {/* Root Route - Redirect based on auth status */}
      <Route
        path="/"
        element={
          loading ? (
            <Box
              display="flex"
              flexDirection="column"
              justifyContent="center"
              alignItems="center"
              minHeight="100vh"
              gap={2}
            >
              <CircularProgress size={40} />
              <Typography variant="body1">Initializing BMAsia CRM...</Typography>
            </Box>
          ) : isAuthenticated ? (
            <Navigate to={homePath(user)} replace />
          ) : (
            <Navigate to="/login" replace />
          )
        }
      />

      {/* Protected Routes - All wrapped in ProtectedLayout */}
      <Route element={<ProtectedLayout />}>
        <Route
          path="/dashboard"
          element={
            <ProtectedRoute requiredModule="dashboard">
              <Dashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/companies"
          element={
            <ProtectedRoute requiredModule="companies">
              <Companies />
            </ProtectedRoute>
          }
        />
        <Route
          path="/companies/new"
          element={
            <ProtectedRoute requiredModule="companies">
              <Navigate to="/companies?new=true" replace />
            </ProtectedRoute>
          }
        />
        <Route
          path="/beat-breeze"
          element={
            <ProtectedRoute requiredModule="beat-breeze">
              <BeatBreeze />
            </ProtectedRoute>
          }
        />
        <Route
          path="/companies/:id"
          element={
            <ProtectedRoute requiredModule="companies">
              <CompanyDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/companies/:id/edit"
          element={
            <ProtectedRoute requiredModule="companies">
              <EditCompanyRedirect />
            </ProtectedRoute>
          }
        />
        <Route
          path="/sales"
          element={
            <ProtectedRoute requiredModule="sales-overview">
              <SalesOverview />
            </ProtectedRoute>
          }
        />
        <Route
          path="/sales/deals"
          element={
            <ProtectedRoute requiredModule="sales-deals">
              <SalesDeals />
            </ProtectedRoute>
          }
        />
        <Route
          path="/opportunities"
          element={
            <ProtectedRoute requiredModule="opportunities">
              <Opportunities />
            </ProtectedRoute>
          }
        />
        <Route
          path="/opportunities/:id"
          element={
            <ProtectedRoute requiredModule="opportunities">
              <OpportunityDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/prospect-sequences"
          element={
            <ProtectedRoute requiredModule="prospect-sequences">
              <ProspectSequences />
            </ProtectedRoute>
          }
        />
        <Route
          path="/ai-drafts"
          element={
            <ProtectedRoute requiredModule="ai-drafts">
              <AIEmailDrafts />
            </ProtectedRoute>
          }
        />
        <Route
          path="/win-back"
          element={
            <ProtectedRoute requiredModule="win-back">
              <WinBack />
            </ProtectedRoute>
          }
        />
        <Route
          path="/research-leads"
          element={
            <ProtectedRoute requiredModule="prospect-sequences">
              <ResearchLeads />
            </ProtectedRoute>
          }
        />
        <Route
          path="/tasks"
          element={
            <ProtectedRoute requiredModule="tasks">
              <Tasks />
            </ProtectedRoute>
          }
        />
        <Route
          path="/tasks/:id"
          element={
            <ProtectedRoute requiredModule="tasks">
              <Tasks />
            </ProtectedRoute>
          }
        />
        <Route
          path="/contracts"
          element={
            <ProtectedRoute requiredModule="contracts">
              <Contracts />
            </ProtectedRoute>
          }
        />
        <Route
          path="/contracts/:id"
          element={
            <ProtectedRoute requiredModule="contracts">
              <ContractDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/renewals"
          element={
            <ProtectedRoute requiredModule="contracts">
              <Renewals />
            </ProtectedRoute>
          }
        />
        <Route
          path="/invoices"
          element={
            <ProtectedRoute requiredModule="invoices">
              <Invoices />
            </ProtectedRoute>
          }
        />
        <Route
          path="/revenue"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <RevenueDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/ar"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <AccountsReceivable />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/ap"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <AccountsPayable />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/pl"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <ProfitLoss />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/cash-flow"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <CashFlow />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/balance-sheet"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <BalanceSheet />
            </ProtectedRoute>
          }
        />
        <Route
          path="/finance/revenue-accrual"
          element={
            <ProtectedRoute requiredModule="finance-reports">
              <RevenueAccrual />
            </ProtectedRoute>
          }
        />

        {/* New navigation routes */}
        <Route
          path="/today"
          element={
            <ProtectedRoute requiredModule="today">
              <ActionCenter />
            </ProtectedRoute>
          }
        />
        <Route
          path="/needs-fixing/:key?"
          element={
            <ProtectedRoute requiredModule="today">
              <NeedsFixing />
            </ProtectedRoute>
          }
        />
        <Route
          path="/review"
          element={
            <ProtectedRoute requiredModule="review">
              <ReviewQueue />
            </ProtectedRoute>
          }
        />
        <Route path="/quick-actions" element={<Navigate to="/today" replace />} />
        <Route
          path="/contacts"
          element={
            <ProtectedRoute requiredModule="contacts">
              <Contacts />
            </ProtectedRoute>
          }
        />
        <Route
          path="/quotes"
          element={
            <ProtectedRoute requiredModule="quotes">
              <Quotes />
            </ProtectedRoute>
          }
        />
        <Route
          path="/quotes/:id"
          element={
            <ProtectedRoute requiredModule="quotes">
              <QuoteDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/targets"
          element={
            <ProtectedRoute requiredModule="targets">
              <SalesTargets />
            </ProtectedRoute>
          }
        />

        {/* Marketing routes */}
        <Route
          path="/campaigns"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <Campaigns />
            </ProtectedRoute>
          }
        />
        <Route
          path="/campaigns/new"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <CampaignCreate />
            </ProtectedRoute>
          }
        />
        <Route
          path="/campaigns/:id"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <CampaignDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/email-templates"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <EmailTemplates />
            </ProtectedRoute>
          }
        />
        <Route
          path="/email-automations"
          element={
            <ProtectedRoute requiredModule="email-automations">
              <EmailAutomations />
            </ProtectedRoute>
          }
        />
        <Route
          path="/email-automations/:id"
          element={
            <ProtectedRoute requiredModule="email-automations">
              <SequenceDetail />
            </ProtectedRoute>
          }
        />
        {/* Backward compatibility redirect */}
        <Route
          path="/email-sequences"
          element={<Navigate to="/email-automations" replace />}
        />
        <Route
          path="/email-sequences/:id"
          element={<Navigate to="/email-automations" replace />}
        />
        <Route
          path="/segments"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <Segments />
            </ProtectedRoute>
          }
        />
        <Route
          path="/segments/new"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <SegmentForm />
            </ProtectedRoute>
          }
        />
        <Route
          path="/segments/:id/edit"
          element={
            <ProtectedRoute requiredModule="campaigns">
              <SegmentForm />
            </ProtectedRoute>
          }
        />

        {/* Tech Support routes */}
        <Route
          path="/tickets"
          element={
            <ProtectedRoute requiredModule="tickets">
              <Tickets />
            </ProtectedRoute>
          }
        />
        <Route
          path="/tickets/new"
          element={
            <ProtectedRoute requiredModule="tickets">
              <TicketForm />
            </ProtectedRoute>
          }
        />
        <Route
          path="/tickets/:id"
          element={
            <ProtectedRoute requiredModule="tickets">
              <TicketDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/tickets/:id/edit"
          element={
            <ProtectedRoute requiredModule="tickets">
              <TicketForm />
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge-base"
          element={
            <ProtectedRoute requiredModule="tickets">
              <KnowledgeBase />
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge-base/new"
          element={
            <ProtectedRoute requiredModule="tickets">
              <KBArticleNew />
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge-base/:id"
          element={
            <ProtectedRoute requiredModule="tickets">
              <KnowledgeBaseArticle />
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge-base/:id/edit"
          element={
            <ProtectedRoute requiredModule="tickets">
              <KBArticleEdit />
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge-base/settings"
          element={
            <ProtectedRoute requiredModule="tickets">
              <KBSettings />
            </ProtectedRoute>
          }
        />
        <Route
          path="/zones"
          element={
            <ProtectedRoute requiredModule="tickets">
              <ZonesUnified />
            </ProtectedRoute>
          }
        />
        <Route
          path="/zones/new"
          element={
            <ProtectedRoute requiredModule="tickets">
              <ZoneNew />
            </ProtectedRoute>
          }
        />
        <Route
          path="/zones/:id"
          element={
            <ProtectedRoute requiredModule="tickets">
              <ZoneDetail />
            </ProtectedRoute>
          }
        />
        <Route
          path="/zones/:id/edit"
          element={
            <ProtectedRoute requiredModule="tickets">
              <ZoneEdit />
            </ProtectedRoute>
          }
        />
        {/* Redirect old zone-status route to zones */}
        <Route
          path="/zone-status"
          element={<Navigate to="/zones" replace />}
        />
        <Route
          path="/tech-details"
          element={
            <ProtectedRoute requiredModule="tickets">
              <ClientTechDetails />
            </ProtectedRoute>
          }
        />

        {/* Admin routes */}
        <Route
          path="/users"
          element={
            <ProtectedRoute requiredModule="users">
              <Users />
            </ProtectedRoute>
          }
        />

        <Route
          path="/case-routing"
          element={
            <ProtectedRoute requiredModule="case-routing">
              <CaseRouting />
            </ProtectedRoute>
          }
        />

        {/* Profile route - accessible to all authenticated users */}
        <Route path="/profile" element={<MyProfile />} />
        <Route
          path="/settings"
          element={
            <ProtectedRoute requiredModule="seasonal-dates">
              <Settings />
            </ProtectedRoute>
          }
        />
        <Route
          path="/contract-templates"
          element={
            <ProtectedRoute requiredModule="contract-templates">
              <ContractTemplates />
            </ProtectedRoute>
          }
        />

        {/* Any address that does not exist */}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

export default App;