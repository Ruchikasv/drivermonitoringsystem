import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import AppLayout from './components/layout/AppLayout';

import DashboardPage from './pages/DashboardPage';
import DriversPage from './pages/DriversPage';
import DriverDetailPage from './pages/DriverDetailPage';
import VehicleManagementPage from './pages/VehicleManagementPage';
import OwnerMonitoringPage from './pages/owner/OwnerMonitoringPage';
import OwnerIncidentsPage from './pages/owner/OwnerIncidentsPage';
import TripsPage from './pages/TripsPage';
import AnalyticsPage from './pages/AnalyticsPage';
import SimulationPage from './pages/developer/SimulationPage';
import SettingsPage from './pages/SettingsPage';
import NotFoundPage from './pages/NotFoundPage';

// Owner Authentication Pages
import { OwnerLoginPage } from './pages/owner/OwnerLoginPage';
import { OwnerRegisterPage } from './pages/owner/OwnerRegisterPage';

// Driver Cab Portal Pages (Isolated clean layout, no sidebar)
import DriverPortalPage from './pages/driver/DriverPortalPage';
import DriverRegisterPage from './pages/driver/DriverRegisterPage';
import DriverAuthPage from './pages/driver/DriverAuthPage';
import DriverMonitoringPage from './pages/driver/DriverMonitoringPage';

import ErrorBoundary from './components/common/ErrorBoundary';

function OwnerScopedLayout() {
  const { owner } = useAuth();
  return <AppLayout key={owner?.owner_id ?? 'unauthenticated'} />;
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ErrorBoundary>
          <Routes>
          {/* Owner Authentication Routes */}
          <Route path="/owner/login" element={<OwnerLoginPage key="owner-login" />} />
          <Route path="/owner/register" element={<OwnerRegisterPage key="owner-register" />} />

          {/* Driver Cab Portal Routes (Independent layout, driver-facing) */}
          <Route path="/driver" element={<DriverPortalPage />} />
          <Route path="/driver/register" element={<DriverRegisterPage />} />
          <Route path="/driver/auth" element={<DriverAuthPage />} />
          <Route path="/driver/monitoring" element={<DriverMonitoringPage />} />

          {/* Owner / Fleet Manager Portal Routes (Protected by Owner Auth) */}
          <Route
            path="/"
            element={
              <ProtectedRoute>
                <OwnerScopedLayout />
              </ProtectedRoute>
            }
          >
            <Route index element={<DashboardPage />} />
            <Route path="dashboard" element={<DashboardPage />} />
            <Route path="drivers" element={<DriversPage />} />
            <Route path="drivers/:id" element={<DriverDetailPage />} />
            <Route path="vehicles" element={<VehicleManagementPage />} />
            <Route path="live-monitoring" element={<OwnerMonitoringPage />} />
            <Route path="incidents" element={<OwnerIncidentsPage />} />
            <Route path="alerts" element={<OwnerIncidentsPage />} />
            <Route path="trips" element={<TripsPage />} />
            <Route path="analytics" element={<AnalyticsPage />} />
            <Route path="simulation" element={<SimulationPage />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="404" element={<NotFoundPage />} />
            <Route path="*" element={<Navigate to="/404" replace />} />
          </Route>
        </Routes>
      </ErrorBoundary>
    </AuthProvider>
  </BrowserRouter>
  );
}


