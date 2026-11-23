import React, { useEffect, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';

export const ProtectedRoute = ({ children }) => {
  const { owner, loading, verifyAuth } = useAuth();
  const location = useLocation();
  const [verifying, setVerifying] = useState(false);

  useEffect(() => {
    // If owner is not set yet (e.g. navigated back from /driver where initial verify was skipped),
    // trigger a live auth check before redirecting.
    if (!owner && !loading && verifyAuth) {
      let isSubscribed = true;
      setVerifying(true);
      verifyAuth().finally(() => {
        if (isSubscribed) setVerifying(false);
      });
      return () => {
        isSubscribed = false;
      };
    }
  }, [owner, loading, verifyAuth]);

  if (loading || verifying) {
    return (
      <div className="min-h-screen bg-slate-950 flex flex-col items-center justify-center text-slate-300">
        <div className="w-10 h-10 border-4 border-indigo-500/20 border-t-indigo-500 rounded-full animate-spin mb-4" />
        <p className="text-sm font-medium tracking-wide">Verifying Fleet Manager Credentials...</p>
      </div>
    );
  }

  if (!owner) {
    return <Navigate to="/owner/login" state={{ from: location }} replace />;
  }

  return children;
};
