import React from 'react';
import { ArrowLeft, BookOpen, Radio, ShieldAlert } from 'lucide-react';
import { Card } from './ui/Card';
import { Button } from './ui/Button';

export function DeveloperPage({ onBack }) {
  const endpoints = [
    { method: 'GET', path: '/', desc: 'Service discovery and health route pointer.', auth: 'Public' },
    { method: 'GET', path: '/health', desc: 'Health check returning {"status": "ok"}.', auth: 'Public' },
    { method: 'POST', path: '/api/plan', desc: 'Validate TripRequest and stream live SSE tool & final itinerary events.', auth: 'Public (5/min IP limit)' },
    { method: 'GET', path: '/api/plan/:id', desc: 'Fetch persisted trip record and tool telemetry logs by UUID.', auth: 'Public' },
    { method: 'POST', path: '/api/chat', desc: 'Refine existing stored trip itinerary via natural-language message and stream SSE updates.', auth: 'Public (5/min IP limit)' },
  ];

  const sseEvents = [
    { event: 'tool_start', desc: 'Emitted before each agent research or itinerary submission tool call.' },
    { event: 'tool_end', desc: 'Emitted after each tool execution finishes (includes validation or API errors if any).' },
    { event: 'replan', desc: 'Emitted when calculated total exceeds budget and the agent revises options.' },
    { event: 'final', desc: 'Emitted once verified with itinerary, summary breakdown, budget verdict, and trip_id.' },
    { event: 'error', desc: 'Emitted if step limits or provider errors prevent completion.' },
  ];

  return (
    <div className="developer-view">
      <div className="developer-nav">
        <Button variant="secondary" onClick={onBack} className="btn-back">
          <ArrowLeft size={14} />
          <span>Back to Planner</span>
        </Button>
      </div>

      <div className="dev-hero">
        <h1 className="dev-heading">Developer API Reference</h1>
        <p className="dev-subtitle">
          Integrate the synchronous planning engine over HTTP &amp; Server-Sent Events (SSE).
        </p>
      </div>

      <div className="dev-sections-grid">
        <Card className="dev-card">
          <div className="dev-card-header">
            <ShieldAlert size={18} className="icon-cerulean" />
            <h3>Access &amp; Rate Limits</h3>
          </div>
          <p className="dev-card-text">
            Planning and chat endpoints are protected by CORS and per-IP rate limiting (5 requests per minute) returning HTTP 429 JSON errors when exceeded.
          </p>
          <div className="code-snippet">
            <code>POST /api/plan • Content-Type: application/json</code>
          </div>
          <div className="dev-notice">
            <span>No Bearer token is required; use CORS allowlisting via FRONTEND_ORIGIN.</span>
          </div>
        </Card>

        <Card className="dev-card">
          <div className="dev-card-header">
            <Radio size={18} className="icon-cerulean" />
            <h3>SSE Stream Events</h3>
          </div>
          <p className="dev-card-text">
            Responses from planning endpoints stream real-time SSE frames (`event: &lt;type&gt;\ndata: &lt;json&gt;`):
          </p>
          <ul className="webhook-list">
            {sseEvents.map((ev) => (
              <li key={ev.event} className="webhook-item">
                <code className="event-tag">{ev.event}</code>
                <span className="event-desc">{ev.desc}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Card className="dev-card mt-6">
        <div className="dev-card-header">
          <BookOpen size={18} className="icon-cerulean" />
          <h3>Endpoints Overview</h3>
        </div>
        <div className="endpoints-table-wrap">
          <table className="endpoints-table">
            <thead>
              <tr>
                <th>Method</th>
                <th>Route</th>
                <th>Auth</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {endpoints.map((ep) => (
                <tr key={`${ep.method}-${ep.path}`}>
                  <td>
                    <span className={`method-badge method-${ep.method.toLowerCase()}`}>{ep.method}</span>
                  </td>
                  <td><code className="route-code">{ep.path}</code></td>
                  <td><span className="auth-tag">{ep.auth}</span></td>
                  <td>{ep.desc}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
