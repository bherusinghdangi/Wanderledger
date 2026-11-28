import React from 'react';
import { AlertCircle, RefreshCw, X } from 'lucide-react';
import { Button } from './ui/Button';

export function ErrorBanner({ error, onDismiss, onRetry }) {
  if (!error) return null;

  return (
    <div className="error-banner" role="alert" aria-live="assertive">
      <div className="error-left">
        <AlertCircle size={20} className="icon-danger" />
        <div className="error-body">
          <strong className="error-title">Planning Encountered An Error</strong>
          <p className="error-msg">{error}</p>
        </div>
      </div>

      <div className="error-actions">
        {onRetry && (
          <Button variant="secondary" className="btn-retry" onClick={onRetry}>
            <RefreshCw size={13} />
            <span>Retry</span>
          </Button>
        )}
        {onDismiss && (
          <button
            type="button"
            className="btn-dismiss-err"
            onClick={onDismiss}
            aria-label="Dismiss error"
          >
            <X size={16} />
          </button>
        )}
      </div>
    </div>
  );
}
