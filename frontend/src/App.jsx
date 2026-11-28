import React, { useState } from 'react';
import { Compass, RotateCcw, ArrowLeft, Terminal, ArrowDown, ChevronDown, ChevronUp } from 'lucide-react';
import { usePlanStream } from './hooks/usePlanStream';
import { TripForm } from './components/TripForm';
import { ToolProgress } from './components/ToolProgress';
import { ItineraryView } from './components/ItineraryView';
import { BudgetChart } from './components/BudgetChart';
import { BudgetSummary } from './components/BudgetSummary';
import { FollowUp } from './components/FollowUp';
import { ErrorBanner } from './components/ErrorBanner';
import { DeveloperPage } from './components/DeveloperPage';
import { SkeletonLoader } from './components/ui/SkeletonLoader';
import { Button } from './components/ui/Button';
import './App.css';

export default function App() {
  const {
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
  } = usePlanStream();

  const [showDevPage, setShowDevPage] = useState(false);
  const [mobileFormOpen, setMobileFormOpen] = useState(true);
  const [lastSubmittedReq, setLastSubmittedReq] = useState(null);

  const isStreaming = status === 'planning';
  const hasPlan = Boolean(itinerary);
  const hasStarted = hasPlan || isStreaming;

  const handleFormSubmit = (formData) => {
    setLastSubmittedReq(formData);
    // On mobile, collapse form accordion after submission
    if (window.innerWidth < 1024) {
      setMobileFormOpen(false);
    }
    planTrip(formData);
  };

  const handleRetry = () => {
    if (lastSubmittedReq) {
      planTrip(lastSubmittedReq);
    }
  };

  if (showDevPage) {
    return (
      <div className="app-shell">
        <header className="top-bar">
          <div className="top-bar-inner">
            <div className="logo-group">
              <svg className="app-logo-svg" width="28" height="28" viewBox="0 0 32 32" fill="none">
                <circle cx="16" cy="16" r="14" stroke="#007BA7" strokeWidth="2" />
                <path d="M10 21L16 7L22 21L16 17L10 21Z" fill="#FF007F" />
                <circle cx="16" cy="16" r="2" fill="#38A9DB" />
              </svg>
              <span className="app-name">WanderLedger</span>
            </div>
          </div>
        </header>
        <main className="app-main-content">
          <DeveloperPage onBack={() => setShowDevPage(false)} />
        </main>
      </div>
    );
  }

  return (
    <div className="app-shell">
      {/* Top Bar */}
      <header className="top-bar">
        <div className="top-bar-inner">
          <div className="logo-group">
            <svg className="app-logo-svg" width="28" height="28" viewBox="0 0 32 32" fill="none" aria-hidden="true">
              <circle cx="16" cy="16" r="14" stroke="#007BA7" strokeWidth="2" />
              <path d="M10 21L16 7L22 21L16 17L10 21Z" fill="#FF007F" />
              <circle cx="16" cy="16" r="2" fill="#38A9DB" />
            </svg>
            <span className="app-name">WanderLedger</span>
          </div>

          <div className="top-bar-actions">
            {isStreaming && (
              <button type="button" className="btn-abort-action" onClick={abort}>
                Stop Generation
              </button>
            )}
            {hasStarted && (
              <Button variant="secondary" onClick={reset} disabled={isStreaming} className="btn-new-trip">
                <RotateCcw size={13} />
                <span>New Trip</span>
              </Button>
            )}
            <button
              type="button"
              className="btn-dev-link"
              onClick={() => setShowDevPage(true)}
              title="API & Developer Reference"
            >
              <Terminal size={15} />
              <span>Developer API</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Container */}
      <main className="app-main-content">
        <ErrorBanner error={error} onDismiss={clearError} onRetry={lastSubmittedReq ? handleRetry : null} />

        <div className="planner-layout">
          {/* Left Column: Trip Form (Sticky on desktop, Accordion on mobile) */}
          <aside className="planner-sidebar">
            {/* Mobile Accordion Header */}
            <div className="mobile-accordion-bar">
              <span>{hasPlan ? `Edit Trip: ${itinerary.destination}` : 'Trip Parameters'}</span>
              <button
                type="button"
                className="btn-accordion-toggle"
                onClick={() => setMobileFormOpen((p) => !p)}
                aria-expanded={mobileFormOpen}
              >
                <span>{mobileFormOpen ? 'Collapse form' : 'Edit trip'}</span>
                {mobileFormOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
              </button>
            </div>

            <div className={`form-panel-wrapper ${!mobileFormOpen ? 'mobile-hidden' : ''}`}>
              <TripForm onSubmit={handleFormSubmit} disabled={isStreaming} />
              {hasPlan && (
                <FollowUp onSendChat={sendChat} disabled={isStreaming} tripId={tripId} />
              )}
            </div>
          </aside>

          {/* Right Column: Execution, Empty State, or Results */}
          <section className="planner-viewport">
            {(events.length > 0 || isStreaming) && (
              <ToolProgress
                events={events}
                isStreaming={isStreaming}
                hasFinalResult={hasPlan}
                currency={itinerary?.currency || lastSubmittedReq?.currency}
              />
            )}

            {/* Empty State */}
            {!hasPlan && !isStreaming && (
              <div className="empty-hero-card">
                <div className="empty-hero-badge">
                  <Compass size={14} className="icon-cerulean" />
                  <span>Evidence-Backed AI Agent</span>
                </div>
                <h1 className="hero-large-heading">
                  Plan your journey with verified quotes &amp; live weather.
                </h1>
                <p className="hero-sentence">
                  Every attraction, forecast, and hotel rate is queried live from OpenTripMap, Open-Meteo, and web sources—guaranteeing deterministic budget math with zero fabricated prices.
                </p>
                <div className="hero-arrow-cue">
                  <span className="arrow-text">Fill out the parameters on the left to begin</span>
                  <div className="arrow-pulse">
                    <ArrowDown size={18} className="desktop-hide" />
                    <ArrowLeft size={18} className="mobile-hide" />
                  </div>
                </div>
                <p className="empty-state-tag">No trip yet</p>
              </div>
            )}

            {/* Loading / Skeleton State */}
            {isStreaming && !hasPlan && <SkeletonLoader />}

            {/* Populated Results View */}
            {hasPlan && (
              <div className="results-stack">
                <BudgetSummary
                  summary={summary}
                  verdict={verdict}
                  currency={itinerary.currency}
                  budget={lastSubmittedReq?.budget}
                />
                <BudgetChart summary={summary} currency={itinerary.currency} />
                <ItineraryView
                  itinerary={itinerary}
                  travelers={lastSubmittedReq?.travelers || 1}
                  byDay={summary?.by_day}
                />
              </div>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}
