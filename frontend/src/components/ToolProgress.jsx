import React, { useState, useEffect, useRef } from 'react';
import {
  CloudSun,
  MapPin,
  Search,
  ClipboardCheck,
  RotateCcw,
  Loader2,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';

const TOOL_META = {
  get_weather: { label: 'Collecting live data', icon: CloudSun },
  search_places: { label: 'Collecting live data', icon: MapPin },
  search_prices: { label: 'Searching prices', icon: Search },
  submit_itinerary: { label: 'Drafting itinerary', icon: ClipboardCheck },
};

export function ToolProgress({ events = [], isStreaming = false, hasFinalResult = false, currency = '' }) {
  const [isCollapsed, setIsCollapsed] = useState(false);
  const containerRef = useRef(null);

  useEffect(() => {
    if (hasFinalResult) {
      setIsCollapsed(true);
    }
  }, [hasFinalResult]);

  useEffect(() => {
    if (!isCollapsed && containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [events, isCollapsed]);

  if (!events || events.length === 0) {
    if (isStreaming) {
      return (
        <div className="tool-progress-panel" aria-live="polite">
          <div className="progress-summary-bar">
            <div className="summary-left">
              <span className="live-pill">
                <span className="live-dot" /> Live Trace
              </span>
              <span className="summary-text">Starting research session...</span>
            </div>
          </div>
          <div className="timeline-container">
            <div className="timeline-item item-active">
              <div className="timeline-icon icon-active">
                <Loader2 size={14} className="spin-icon" />
              </div>
              <div className="timeline-body">
                <div className="timeline-head">
                  <span className="timeline-label">Initializing Agent</span>
                  <span className="timeline-status">
                    <span className="status-running">
                      <Loader2 size={12} className="spin-icon" /> analyzing
                    </span>
                  </span>
                </div>
                <div className="timeline-query">
                  Synthesizing destination parameters, weather constraints, and pricing criteria...
                </div>
              </div>
            </div>
          </div>
        </div>
      );
    }
    return null;
  }

  // Correlate tool_start, tool_end, replan
  const timeline = [];
  const openStarts = {};

  events.forEach((ev, idx) => {
    if (ev.type === 'tool_start') {
      const item = {
        id: ev.id || `start-${idx}`,
        tool: ev.tool,
        args: ev.args,
        stage: ev.stage || (TOOL_META[ev.tool]?.label || ev.tool),
        startTime: ev.timestamp,
        status: 'running',
        durationMs: null,
        result: null,
      };
      timeline.push(item);
      openStarts[ev.tool] = item;
    } else if (ev.type === 'tool_end') {
      const match = openStarts[ev.tool];
      if (match) {
        match.status = 'completed';
        match.result = ev.result;
        if (match.startTime && ev.timestamp) {
          match.durationMs = Math.max(0, new Date(ev.timestamp) - new Date(match.startTime));
        }
        delete openStarts[ev.tool];
      } else {
        timeline.push({
          id: ev.id || `end-${idx}`,
          tool: ev.tool,
          stage: ev.stage || (TOOL_META[ev.tool]?.label || ev.tool),
          status: 'completed',
          result: ev.result,
        });
      }
    } else if (ev.type === 'replan') {
      timeline.push({
        id: ev.id || `replan-${idx}`,
        isReplan: true,
        stage: 'Revising for budget',
        replan_count: ev.replan_count,
        over_by: ev.over_by,
        instruction: ev.instruction,
      });
    }
  });

  const completedCount = timeline.filter((t) => t.status === 'completed').length;
  const replanCount = timeline.filter((t) => t.isReplan).length;

  return (
    <div className="tool-progress-panel" aria-live="polite">
      <div className="progress-summary-bar">
        <div className="summary-left">
          {isStreaming ? (
            <span className="live-pill">
              <span className="live-dot" /> Live Trace
            </span>
          ) : hasFinalResult ? (
            <span className="done-pill">
              <CheckCircle2 size={13} className="text-success" /> Trace Completed
            </span>
          ) : (
            <span className="failed-pill">
              <XCircle size={13} className="text-danger" /> Trace failed
            </span>
          )}
          <span className="summary-text">
            {completedCount} tool actions
            {replanCount > 0 && <span className="warning-pill"> • {replanCount} replans</span>}
          </span>
        </div>
        <button
          type="button"
          className="btn-toggle-trace"
          onClick={() => setIsCollapsed((prev) => !prev)}
          aria-expanded={!isCollapsed}
        >
          <span>{isCollapsed ? 'Show trace' : 'Hide trace'}</span>
          {isCollapsed ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
        </button>
      </div>

      {!isCollapsed && (
        <div className="timeline-container" ref={containerRef}>
          {timeline.map((item) => {
            if (item.isReplan) {
              return (
                <div key={item.id} className="timeline-item replan-row">
                  <div className="timeline-icon icon-warning">
                    <RotateCcw size={14} />
                  </div>
                  <div className="timeline-body">
                    <div className="timeline-title text-warning">
                      Budget Exceeded • Replan Attempt #{item.replan_count}
                    </div>
                    <div className="timeline-desc">
                      Over by {currency ? `${currency} ` : ''}{item.over_by}. Revising itinerary to find lower-cost options.
                    </div>
                  </div>
                </div>
              );
            }

            const meta = TOOL_META[item.tool] || { label: item.tool, icon: Search };
            const IconComponent = meta.icon;
            const hasError = item.result && item.result.error;

            return (
              <div
                key={item.id}
                className={`timeline-item ${item.status === 'running' ? 'item-active' : ''}`}
              >
                <div className={`timeline-icon ${item.status === 'running' ? 'icon-active' : 'icon-done'}`}>
                  <IconComponent size={14} />
                </div>
                <div className="timeline-body">
                  <div className="timeline-head">
                    <span className="timeline-label">{item.stage || meta.label}</span>
                    <span className="timeline-status">
                      {item.status === 'running' ? (
                        <span className="status-running">
                          <Loader2 size={12} className="spin-icon" /> running
                        </span>
                      ) : hasError ? (
                        <span className="status-err">
                          <XCircle size={12} /> issue noted
                        </span>
                      ) : (
                        <span className="status-ok">
                          <CheckCircle2 size={12} />
                          {item.durationMs !== null && ` ${(item.durationMs / 1000).toFixed(2)}s`}
                        </span>
                      )}
                    </span>
                  </div>
                  {item.args && (
                    <div className="timeline-args">
                      {item.tool === 'get_weather' && `Forecast: ${item.args.city || 'target destination'}`}
                      {item.tool === 'search_places' && `Query: "${item.args.query || item.args.city || 'places'}"`}
                      {item.tool === 'search_prices' && `Rates: "${item.args.query || 'rates'}"`}
                      {item.tool === 'submit_itinerary' && 'Verifying constraints, places, quotes & totals'}
                    </div>
                  )}
                  {hasError && (
                    <div className="timeline-err-detail">
                      {item.result.error}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
