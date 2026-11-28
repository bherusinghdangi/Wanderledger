import React from 'react';
import { Plane, Clock } from 'lucide-react';
import { Badge } from './ui/Badge';
import { Card } from './ui/Card';

export function FlightCard({ item, currency = 'USD' }) {
  // Render ONLY for items whose source is "api" and whose category is flight
  if (!item || item.source !== 'api' || item.category !== 'flight') {
    return null;
  }

  const { airline, times, stops, total_price, fetched_at, name } = item;

  return (
    <Card className="flight-hotel-card flight-card">
      <div className="fh-header">
        <div className="fh-title-wrap">
          <Plane size={16} className="icon-cerulean" />
          <strong className="fh-name">{airline || name || 'Flight'}</strong>
        </div>
        <Badge variant="live" />
      </div>

      <div className="fh-details-grid">
        {times && (
          <div className="fh-detail-item">
            <Clock size={13} className="text-muted" />
            <span>{times}</span>
          </div>
        )}
        {stops !== undefined && (
          <div className="fh-detail-item">
            <span>{stops === 0 ? 'Direct / Non-stop' : `${stops} stop(s)`}</span>
          </div>
        )}
      </div>

      <div className="fh-footer">
        <div className="fh-price-block">
          <span className="fh-total-price">
            {currency} {total_price || item.unit_price}
          </span>
          {fetched_at && <span className="fh-fetched">Fetched: {fetched_at}</span>}
        </div>
        <span className="fh-dynamic-notice">Prices can change</span>
      </div>
    </Card>
  );
}
