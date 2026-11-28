import React from 'react';
import { CheckCircle2, Zap, AlertCircle, HelpCircle } from 'lucide-react';

export function Badge({ variant = 'verified', label, children, className = '' }) {
  let icon = null;
  let defaultLabel = '';
  let badgeClass = '';

  switch (variant) {
    case 'verified':
      icon = <CheckCircle2 className="badge-icon" size={14} aria-hidden="true" />;
      defaultLabel = 'Verified (web)';
      badgeClass = 'badge-success';
      break;
    case 'live':
      icon = <Zap className="badge-icon" size={14} aria-hidden="true" />;
      defaultLabel = 'Live price';
      badgeClass = 'badge-live';
      break;
    case 'estimate':
      icon = <AlertCircle className="badge-icon" size={14} aria-hidden="true" />;
      defaultLabel = 'AI estimate, not a quote';
      badgeClass = 'badge-warning';
      break;
    case 'unpriced':
      icon = <HelpCircle className="badge-icon" size={14} aria-hidden="true" />;
      defaultLabel = 'Price not found';
      badgeClass = 'badge-muted';
      break;
    default:
      badgeClass = 'badge-default';
  }

  return (
    <span className={`status-badge ${badgeClass} ${className}`}>
      {icon}
      <span className="badge-text">{label || children || defaultLabel}</span>
    </span>
  );
}
