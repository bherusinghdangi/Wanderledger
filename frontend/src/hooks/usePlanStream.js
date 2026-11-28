import { useState, useRef, useCallback } from 'react';
import { fetchEventSource } from '@microsoft/fetch-event-source';

// In dev the Vite proxy forwards /api/* to Flask, so relative '' works seamlessly.
// In production, uses VITE_API_URL or defaults to the live Render backend.
const API_BASE = (
  import.meta.env.VITE_API_URL ||
  (import.meta.env.PROD ? 'https://wanderledger.onrender.com' : '')
).replace(/\/+$/, '');

export function usePlanStream() {
  const [events, setEvents] = useState([]);
  const [itinerary, setItinerary] = useState(null);
  const [summary, setSummary] = useState(null);
  const [verdict, setVerdict] = useState(null);
  const [status, setStatus] = useState('idle'); // 'idle' | 'planning' | 'complete' | 'error'
  const [error, setError] = useState(null);
  const [tripId, setTripId] = useState(null);

  const abortControllerRef = useRef(null);

  const abort = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setStatus((prev) => (prev === 'planning' ? 'idle' : prev));
  }, []);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  const reset = useCallback(() => {
    abort();
    setEvents([]);
    setItinerary(null);
    setSummary(null);
    setVerdict(null);
    setStatus('idle');
    setError(null);
    setTripId(null);
  }, [abort]);

  const executeStream = useCallback(async (url, bodyData, isChat = false) => {
    // Abort any existing stream
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }

    const controller = new AbortController();
    abortControllerRef.current = controller;

    setError(null);
    setStatus('planning');

    if (!isChat) {
      // Fresh plan resets previous itinerary & events
      setEvents([]);
      setItinerary(null);
      setSummary(null);
      setVerdict(null);
      setTripId(null);
    }

    try {
      await fetchEventSource(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(bodyData),
        signal: controller.signal,
        openWhenHidden: true, // Prevents tab switches from triggering re-POSTs
        async onopen(response) {
          if (response.ok && response.headers.get('content-type')?.includes('text/event-stream')) {
            return; // connection established
          }

          let errorMessage = `Request failed (HTTP ${response.status})`;
          try {
            const errJson = await response.json();
            if (errJson.errors && Array.isArray(errJson.errors)) {
              errorMessage = errJson.errors
                .map((e) => `${e.loc?.join('.') || 'field'}: ${e.msg}`)
                .join('; ');
            } else if (errJson.error) {
              errorMessage = typeof errJson.error === 'string' ? errJson.error : JSON.stringify(errJson.error);
            }
          } catch (_) {
            // response was not JSON
          }

          const openError = new Error(errorMessage);
          setError(errorMessage);
          setStatus('error');
          throw openError; // Stops fetch-event-source from retrying
        },
        onmessage(msg) {
          if (!msg.data) return;

          try {
            const payload = JSON.parse(msg.data);
            const eventType = msg.event || payload.type || 'message';
            const timestamp = new Date();

            if (eventType === 'tool_start') {
              setEvents((prev) => [
                ...prev,
                {
                  id: `start-${Date.now()}-${Math.random()}`,
                  type: 'tool_start',
                  step: payload.step,
                  tool: payload.tool || payload.name,
                  args: payload.args || payload.arguments,
                  timestamp,
                },
              ]);
            } else if (eventType === 'tool_end') {
              setEvents((prev) => [
                ...prev,
                {
                  id: `end-${Date.now()}-${Math.random()}`,
                  type: 'tool_end',
                  step: payload.step,
                  tool: payload.tool || payload.name,
                  result: payload.result || payload.output,
                  timestamp,
                },
              ]);
            } else if (eventType === 'replan') {
              setEvents((prev) => [
                ...prev,
                {
                  id: `replan-${Date.now()}-${Math.random()}`,
                  type: 'replan',
                  replan_count: payload.replan_count,
                  over_by: payload.over_by,
                  instruction: payload.instruction,
                  timestamp,
                },
              ]);
            } else if (eventType === 'final') {
              if (payload.itinerary) setItinerary(payload.itinerary);
              if (payload.summary) setSummary(payload.summary);
              if (payload.verdict) setVerdict(payload.verdict);
              if (payload.trip_id) setTripId(payload.trip_id);
              setStatus('complete');
            } else if (eventType === 'error') {
              setError(payload.message || 'An error occurred during planning.');
              setStatus('error');
            }
          } catch (jsonErr) {
            console.error('Error parsing SSE event data:', jsonErr, msg.data);
          }
        },
        onerror(err) {
          // Hard requirement: Throw inside onerror so fetch-event-source never retries forever
          const msg = err.message || 'Streaming connection lost.';
          setError(msg);
          setStatus('error');
          throw err;
        },
        onclose() {
          // Normal stream termination
          setStatus((prev) => (prev === 'planning' ? 'complete' : prev));
        },
      });
    } catch (err) {
      if (controller.signal.aborted) {
        setStatus('idle');
      } else {
        setError(err.message || 'Unexpected connection error');
        setStatus('error');
      }
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
    }
  }, []);

  const planTrip = useCallback(
    (formData) => {
      return executeStream(`${API_BASE}/api/plan`, formData, false);
    },
    [executeStream]
  );

  const sendChat = useCallback(
    (message) => {
      if (!tripId) {
        setError('No active trip to refine. Please generate a trip first.');
        return;
      }
      return executeStream(`${API_BASE}/api/chat`, { trip_id: tripId, message }, true);
    },
    [executeStream, tripId]
  );

  return {
    events,
    itinerary,
    summary,
    verdict,
    status,
    error,
    tripId,
    abort,
    clearError,
    reset,
    planTrip,
    sendChat,
  };
}
