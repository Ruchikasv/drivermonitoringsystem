import React, { useState, useEffect, useMemo, useRef } from 'react';
import TripHistoryTable from '../components/trips/TripHistoryTable';
import LoadingState from '../components/common/LoadingState';
import ErrorState from '../components/common/ErrorState';
import { tripService } from '../services/tripService';
import { alcoholService } from '../services/alcoholService';
import { Search, Filter, Route, ShieldAlert, AlertTriangle, RefreshCw, KeyRound, CheckCircle2, Clock, Cpu, WifiOff } from 'lucide-react';

export default function TripsPage() {
  const [trips, setTrips] = useState([]);
  const [alcoholData, setAlcoholData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('ALL');

  // Lockout resolution state
  const [isResolveModalOpen, setIsResolveModalOpen] = useState(false);
  const [resolutionReason, setResolutionReason] = useState('');
  const [resolving, setResolving] = useState(false);
  const [resolveError, setResolveError] = useState(null);

  const inFlightRef = useRef(false);

  const fetchTripsAndAlcohol = async (silent = false) => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      if (!silent) setLoading(true);
      const [tripsData, alcData] = await Promise.all([
        tripService.getTrips(),
        alcoholService.getAlcoholStatus().catch(() => null),
      ]);
      setTrips(tripsData || []);
      if (alcData) setAlcoholData(alcData);
      setError(null);
    } catch (err) {
      if (!silent) setError(err.message || 'Failed to fetch trip records.');
    } finally {
      inFlightRef.current = false;
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    fetchTripsAndAlcohol(false);
    // Real-time polling every 3.5s to track sensor readings, lockouts, acknowledgements & resolutions
    const interval = setInterval(() => {
      fetchTripsAndAlcohol(true);
    }, 3500);
    return () => clearInterval(interval);
  }, []);

  const handleResolveLockout = async () => {
    if (!resolutionReason.trim()) {
      setResolveError('A substantive resolution reason is required by safety protocol.');
      return;
    }
    setResolving(true);
    setResolveError(null);
    try {
      await alcoholService.resolveLockout(resolutionReason.trim());
      setIsResolveModalOpen(false);
      setResolutionReason('');
      // Immediately refresh trips and alcohol status
      await fetchTripsAndAlcohol(true);
    } catch (err) {
      setResolveError(err.response?.data?.detail || err.message || 'Failed to resolve safety lockout.');
    } finally {
      setResolving(false);
    }
  };

  const isLocked = Boolean(alcoholData?.is_locked || trips.some((t) => t.is_locked_out));
  const sensorState = alcoholData?.state || 'NORMAL';

  const filteredTrips = useMemo(() => {
    return trips.filter((t) => {
      const matchesStatus = status === 'ALL' || t.status === status;
      const query = search.toLowerCase().trim();
      const matchesSearch =
        !query ||
        t.trip_id.toLowerCase().includes(query) ||
        t.driver_name.toLowerCase().includes(query) ||
        t.origin.toLowerCase().includes(query) ||
        t.destination.toLowerCase().includes(query) ||
        t.vehicle_plate.toLowerCase().includes(query);

      return matchesStatus && matchesSearch;
    });
  }, [trips, search, status]);

  if (loading) return <LoadingState message="Loading commercial trip dispatches…" />;
  if (error) return <ErrorState message={error} onRetry={() => fetchTripsAndAlcohol(false)} />;

  return (
    <div className="space-y-6">
      {/* Active Persistent Safety Lockout Banner */}
      {isLocked && (
        <div className="p-4 rounded-2xl bg-rose-50 border-2 border-rose-300 shadow-md animate-in fade-in duration-300">
          <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div className="flex items-start gap-3">
              <div className="p-2.5 rounded-xl bg-rose-600 text-white shadow-sm shrink-0 mt-0.5">
                <ShieldAlert className="w-5 h-5 animate-pulse" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-extrabold text-rose-950 text-sm tracking-tight">
                    PERSISTENT ALCOHOL SAFETY LOCKOUT ACTIVE
                  </span>
                  <span className="px-2 py-0.5 rounded text-[10px] font-extrabold bg-rose-200 text-rose-900 border border-rose-300 uppercase">
                    Trips Restricted
                  </span>
                </div>
                <p className="mt-1 text-xs text-rose-800 leading-relaxed max-w-2xl">
                  The MQ-3 sensor hardware detected potential alcohol vapors exceeding calibrated thresholds.
                  Vehicle operation is restricted. Per Euro NCAP 2026 safety policy, this lockout remains strictly enforced
                  even if analog readings return below threshold until explicitly cleared by an authorized fleet owner.
                </p>
                {alcoholData?.lockout && (
                  <div className="mt-2 flex flex-wrap items-center gap-4 text-[11px] font-mono text-rose-900 bg-rose-100/70 px-3 py-1.5 rounded-lg border border-rose-200 w-fit">
                    <span>Event ID: <strong>{alcoholData.lockout.event_id}</strong></span>
                    <span>Detected Reading: <strong>{alcoholData.lockout.raw_reading}</strong> (Threshold: {alcoholData.threshold})</span>
                    <span>Status: <strong>{alcoholData.lockout.is_acknowledged ? 'Acknowledged (Lockout Maintained)' : 'Unacknowledged'}</strong></span>
                  </div>
                )}
              </div>
            </div>

            <button
              onClick={() => setIsResolveModalOpen(true)}
              className="px-4 py-2 bg-rose-600 hover:bg-rose-700 text-white font-bold text-xs rounded-xl shadow transition shrink-0 flex items-center gap-1.5 cursor-pointer"
            >
              <KeyRound className="w-4 h-4" />
              Resolve Lockout
            </button>
          </div>
        </div>
      )}

      {/* Non-Lockout Hardware Sensor Phase Notices */}
      {!isLocked && sensorState === 'WARMING_UP' && (
        <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Clock className="w-4 h-4 text-amber-600 animate-spin shrink-0" />
            <span>
              <strong>MQ-3 Sensor Pre-Trip Warm-Up:</strong> Clean-air heater is warming up. Calibration will establish clean baseline before active trips.
            </span>
          </div>
          {alcoholData?.warmup_remaining_seconds > 0 && (
            <span className="font-mono font-bold text-amber-800 bg-amber-100 px-2.5 py-0.5 rounded border border-amber-200 text-[11px]">
              {alcoholData.warmup_remaining_seconds}s remaining
            </span>
          )}
        </div>
      )}

      {!isLocked && sensorState === 'CALIBRATING' && (
        <div className="p-3.5 rounded-xl bg-indigo-50 border border-indigo-200 text-xs text-indigo-900 flex items-center gap-2">
          <Cpu className="w-4 h-4 text-indigo-600 animate-pulse shrink-0" />
          <span>
            <strong>Clean-Air Baseline Calibration:</strong> Capturing clean atmospheric baseline samples from sensor hardware.
          </span>
        </div>
      )}

      {!isLocked && sensorState === 'SENSOR_FAULT' && (
        <div className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-900 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
          <span>
            <strong>MQ-3 Sensor Hardware Fault:</strong> Sensor telemetry is reporting invalid/out-of-bounds readings. Check Arduino connection.
          </span>
        </div>
      )}

      {/* Notice Banner */}
      <div className="p-3.5 rounded-xl bg-blue-50 border border-blue-100 text-xs text-blue-900 flex items-start gap-2.5">
        <Route className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
        <div className="flex-1">
          <div className="flex items-center justify-between">
            <span className="font-bold text-blue-950 block text-xs">
              Commercial Fleet Monitoring & Trip Dispatches
            </span>
            <span className="text-[10px] text-blue-600 font-medium flex items-center gap-1">
              <span className="w-1.5 h-1.5 rounded-full bg-blue-600 animate-pulse"></span>
              Live Synced (every 3.5s)
            </span>
          </div>
          <p className="mt-0.5 text-blue-800">
            Trip logs reflect active and completed monitoring sessions from the database. Duration, driver safety scores, vehicle telemetry, and MQ-3 alcohol lockout statuses are synchronized in real time.
          </p>
        </div>
      </div>

      {/* Top Filter Bar */}
      <div className="flex flex-col sm:flex-row items-center justify-between gap-3 bg-white p-4 rounded-xl border border-slate-200 shadow-subtle">
        <div className="relative w-full sm:w-80">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search trip ID, driver, origin, destination…"
            className="w-full pl-9 pr-4 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500 transition-colors"
          />
        </div>

        <div className="flex items-center gap-2 w-full sm:w-auto">
          <Filter className="w-3.5 h-3.5 text-slate-400" />
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            className="text-xs py-2 px-3 rounded-lg border border-slate-200 bg-slate-50 text-slate-700 font-medium focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500 transition-colors"
          >
            <option value="ALL">All Trip Statuses</option>
            <option value="RUNNING">In Progress (Active)</option>
            <option value="PAUSED">Paused (Standby)</option>
            <option value="COMPLETED">Completed</option>
          </select>
        </div>
      </div>

      {/* Trips Table */}
      <TripHistoryTable trips={filteredTrips} />

      {/* Owner Authorized Lockout Resolution Modal */}
      {isResolveModalOpen && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-xs z-50 flex items-center justify-center p-4">
          <div className="bg-white border border-slate-200 rounded-2xl p-6 sm:p-7 max-w-lg w-full shadow-2xl animate-in zoom-in-95">
            <div className="w-12 h-12 rounded-2xl bg-rose-50 text-rose-600 border border-rose-200 flex items-center justify-center mx-auto mb-4">
              <KeyRound className="w-6 h-6" />
            </div>

            <h3 className="text-xl font-bold text-slate-900 text-center mb-1">
              Owner-Authorized Lockout Clearance
            </h3>
            <p className="text-xs text-slate-600 text-center mb-4 leading-relaxed">
              As an authorized fleet owner/manager, you may resolve this persistent alcohol lockout after
              conducting mandatory secondary verification (e.g. evidentiary fuel-cell breathalyzer or medical test).
            </p>

            {resolveError && (
              <div className="mb-4 p-3 bg-rose-50 border border-rose-200 rounded-xl text-xs text-rose-700 flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{resolveError}</span>
              </div>
            )}

            <div className="mb-4">
              <label className="block text-xs font-bold text-slate-700 mb-1">
                Audit Clearance Rationale (Mandatory)
              </label>
              <textarea
                rows={3}
                value={resolutionReason}
                onChange={(e) => setResolutionReason(e.target.value)}
                placeholder="e.g. Handheld certified breathalyzer verified 0.00% BAC. Clean air sensor recalibration conducted."
                className="w-full text-xs p-3 rounded-xl border border-slate-300 bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-rose-500/20 focus:border-rose-500"
              />
            </div>

            <div className="flex gap-3 justify-end">
              <button
                type="button"
                disabled={resolving}
                onClick={() => {
                  setIsResolveModalOpen(false);
                  setResolveError(null);
                }}
                className="px-4 py-2 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg transition"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={resolving}
                onClick={handleResolveLockout}
                className="px-4 py-2 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-700 rounded-lg transition flex items-center gap-1.5"
              >
                {resolving ? 'Clearing Lockout...' : 'Authorize Clearance'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
