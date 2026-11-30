import React, { useState } from 'react';
import { ExternalLink, ChevronDown, ChevronUp } from 'lucide-react';
import { Badge } from './ui/Badge';

export function ItemRow({ item, currency = 'USD' }) {
  const [showQuote, setShowQuote] = useState(false);

  if (!item) return null;

  const isWeb = item.source === 'web';
  const isApi = item.source === 'api';
  const isEstimate = item.source === 'llm_estimate';

  let hostname = '';
  if (item.evidence?.url) {
    try {
      hostname = new URL(item.evidence.url).hostname.replace(/^www\./, '');
    } catch (_) {
      hostname = item.evidence.url;
    }
  }

  const basisMap = {
    specific_dates: { label: 'Price for your dates', className: 'basis-specific' },
    lowest_any_date: { label: 'Lowest fare seen (any date)', className: 'basis-lowest' },
    typical: { label: 'Typical price', className: 'basis-typical' },
    unknown: { label: 'Basis not stated', className: 'basis-unknown' },
  };
  const basisInfo = basisMap[item.price_basis] || basisMap.unknown;
  const isDateSpecific = item.price_basis === 'specific_dates';

  return (
    <div className="item-row">
      <div className="item-row-main">
        <div className="item-info">
          <span className="item-cat-label">{item.category}</span>
          <strong className="item-name">{item.name}</strong>
        </div>

        <div className="item-pricing">
          <span className="item-price">
            {item.currency || currency} {item.unit_price}
          </span>
          <span className="item-unit">
            /{item.quantity} {item.unit_label}
            {item.per_traveler ? ' (per traveler)' : ' (traveler basis unspecified)'}
          </span>
        </div>
      </div>

      <div className="item-badge-row">
        {isWeb && <Badge variant="verified" label="Source-cited" />}
        {isApi && <Badge variant="live" />}
        {isEstimate && <Badge variant="estimate" />}

        {/* Basis Chip */}
        <span className={`basis-chip ${basisInfo.className}`}>
          {basisInfo.label}
        </span>

        {item.category === 'flight' && item.trip_type && (
          <span className="basis-chip basis-triptype">
            {item.trip_type === 'round_trip' ? 'Round-trip' : item.trip_type === 'one_way' ? 'One-way' : 'Trip type unknown'}
          </span>
        )}

        {isWeb && item.evidence && (
          <div className="web-evidence-actions">
            {item.evidence.url && (
              <a
                href={item.evidence.url}
                target="_blank"
                rel="noopener noreferrer"
                className="evidence-host-link"
              >
                <span>{hostname || 'Source'}</span>
                <ExternalLink size={12} />
              </a>
            )}
            {item.evidence.quote && (
              <button
                type="button"
                className="btn-why-price"
                onClick={() => setShowQuote((p) => !p)}
                aria-expanded={showQuote}
              >
                <span>Why this price</span>
                {showQuote ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
              </button>
            )}
          </div>
        )}
      </div>

      {!isDateSpecific && (
        <div className="indicative-source-notice">
          Indicative price from {hostname || 'the source'}. Check the source for your dates.
        </div>
      )}

      {showQuote && item.evidence?.quote && (
        <div className="why-price-panel">
          <blockquote className="quote-text">"{item.evidence.quote}"</blockquote>
        </div>
      )}
    </div>
  );
}
