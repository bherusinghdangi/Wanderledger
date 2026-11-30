import React from 'react';
import { HelpCircle, Plane } from 'lucide-react';
import { DayCard } from './DayCard';
import { ItemRow } from './ItemRow';
import { FlightCard } from './FlightCard';
import { Card } from './ui/Card';
import { Badge } from './ui/Badge';

export function ItineraryView({ itinerary, travelers = 1, byDay = {} }) {
  if (!itinerary) {
    return (
      <div className="empty-itinerary">
        <p className="empty-text">No trip yet</p>
      </div>
    );
  }

  const { destination, currency = 'USD', days = [], unpriced = [] } = itinerary;

  const pricedFlights = days.flatMap((d) =>
    (d.items || [])
      .filter((item) => item.category === 'flight')
      .map((item) => ({ day: d.day, item }))
  );
  const unpricedFlights = (unpriced || []).filter((u) => u.category === 'flight');
  const hasFlightSection = pricedFlights.length > 0 || unpricedFlights.length > 0;

  return (
    <div className="itinerary-view">
      <div className="itinerary-header">
        <div className="dest-title-wrap">
          <span className="eyebrow-accent">Planned Destination</span>
          <h2 className="dest-heading">{destination}</h2>
        </div>
        <div className="itinerary-meta-badges">
          <span className="meta-chip">{days.length} Days</span>
          <span className="meta-chip">Base: {currency}</span>
          {itinerary.served_by && (
            <span
              className={`meta-chip chip-served-by ${itinerary.served_by.failover ? 'chip-failover' : ''}`}
              title={`Served by ${itinerary.served_by.provider}:${itinerary.served_by.model} (${itinerary.served_by.calls?.length || 1} calls)`}
            >
              {itinerary.served_by.provider}:{itinerary.served_by.model}
              {itinerary.served_by.failover ? ' (failover)' : ''}
            </span>
          )}
        </div>
      </div>

      {hasFlightSection && (
        <Card className="flights-summary-card">
          <div className="flights-summary-header">
            <div className="flights-summary-title">
              <Plane size={16} className="icon-cerulean" />
              <h3>Flights &amp; Airfare</h3>
            </div>
            <span className="meta-chip">
              {pricedFlights.length > 0 ? `${pricedFlights.length} Priced` : 'Quote Unavailable'}
            </span>
          </div>

          <div className="flights-summary-list">
            {pricedFlights.map(({ day, item }, idx) =>
              item.source === 'api' ? (
                <FlightCard key={`pf-${day}-${idx}`} item={item} currency={currency} />
              ) : (
                <ItemRow key={`pf-${day}-${idx}`} item={item} currency={currency} />
              )
            )}
            {unpricedFlights.map((u, idx) => (
              <div key={`uf-${idx}`} className="unpriced-row">
                <div className="unpriced-main">
                  <span className="item-cat-label">{u.category}</span>
                  <strong className="unpriced-name">{u.name}</strong>
                </div>
                <div className="unpriced-reason-block">
                  <Badge variant="unpriced" />
                  <span className="reason-str">{u.reason}</span>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="days-stack">
        {days.map((day) => (
          <DayCard
            key={day.day}
            day={day}
            currency={currency}
            travelers={travelers}
            backendDayTotal={byDay?.[day.day] ?? byDay?.[String(day.day)]}
          />
        ))}
      </div>

      {unpriced && unpriced.length > 0 && (
        <Card className="unpriced-card">
          <div className="unpriced-header">
            <div className="unpriced-title">
              <HelpCircle size={16} className="text-warning" />
              <h3>Unpriced Items ({unpriced.length})</h3>
            </div>
            <p className="unpriced-explainer">
              These items could not be verified with live web quotes and are excluded from the calculated total.
            </p>
          </div>

          <div className="unpriced-list">
            {unpriced.map((item, idx) => (
              <div key={idx} className="unpriced-row">
                <div className="unpriced-main">
                  <span className="item-cat-label">{item.category}</span>
                  <strong className="unpriced-name">{item.name}</strong>
                </div>
                <div className="unpriced-reason-block">
                  <Badge variant="unpriced" />
                  <span className="reason-str">{item.reason}</span>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
