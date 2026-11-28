import React from 'react';
import { CloudSun, Sun, Moon, Sunrise, MapPin } from 'lucide-react';
import { Card } from './ui/Card';
import { ItemRow } from './ItemRow';
import { FlightCard } from './FlightCard';
import { HotelCard } from './HotelCard';

function getWeatherDesc(code) {
  if (code === 0) return 'Clear Sky';
  if ([1, 2, 3].includes(code)) return 'Partly Cloudy';
  if ([45, 48].includes(code)) return 'Foggy';
  if ([51, 53, 55, 61, 63, 65, 80, 81, 82].includes(code)) return 'Rain';
  if ([71, 73, 75, 77, 85, 86].includes(code)) return 'Snow';
  if ([95, 96, 99].includes(code)) return 'Thunderstorm';
  return 'Cloudy';
}

const SLOT_META = {
  morning: { label: 'Morning', icon: Sunrise },
  afternoon: { label: 'Afternoon', icon: Sun },
  evening: { label: 'Evening', icon: Moon },
};

export function DayCard({ day, currency = 'USD', travelers = 1, backendDayTotal = null }) {
  if (!day) return null;

  const weather = day.weather;
  const activities = day.activities || [];
  const items = day.items || [];

  // Prefer backend's FX-converted subtotal; fall back to item sum only if unavailable
  const parsedBackendTotal =
    backendDayTotal !== null && backendDayTotal !== undefined
      ? parseFloat(backendDayTotal)
      : NaN;
  const daySubtotal = !Number.isNaN(parsedBackendTotal)
    ? parsedBackendTotal
    : items.reduce((acc, itm) => {
        const unitPrice = parseFloat(itm.unit_price) || 0;
        const qty = parseFloat(itm.quantity) || 1;
        const mult = itm.per_traveler ? travelers : 1;
        return acc + unitPrice * qty * mult;
      }, 0);

  return (
    <Card className="day-card">
      <div className="day-card-header">
        <div className="day-title-group">
          <span className="day-num-tag">Day {day.day}</span>
          {day.date && <span className="day-date-label">{day.date}</span>}
        </div>

        <div className="day-weather-chip">
          {weather && weather.temp_max !== undefined && weather.temp_max !== null ? (
            <div className="weather-chip-content">
              <CloudSun size={14} className="icon-cerulean" />
              <span>
                {getWeatherDesc(weather.weathercode)}{' '}
                <strong>{weather.temp_min}°C – {weather.temp_max}°C</strong>
              </span>
              {weather.precipitation_prob !== null && weather.precipitation_prob !== undefined && (
                <span className="weather-rain-prob">({weather.precipitation_prob}% rain)</span>
              )}
            </div>
          ) : (
            <span className="weather-chip-muted">No forecast available</span>
          )}
        </div>
      </div>

      {/* Activities Timeline */}
      <div className="day-section">
        <h4 className="section-mini-heading">Activities</h4>
        {activities.length === 0 ? (
          <p className="empty-subtext">Free exploration / flexible timing</p>
        ) : (
          <div className="activities-slot-list">
            {activities.map((act, actIdx) => {
              const meta = SLOT_META[act.slot] || { label: act.slot, icon: MapPin };
              const SlotIcon = meta.icon;
              return (
                <div key={actIdx} className="activity-slot-item">
                  <div className="slot-pill">
                    <SlotIcon size={12} />
                    <span>{meta.label}</span>
                  </div>
                  <div className="activity-body">
                    <span className="activity-title">{act.name}</span>
                    {act.xid && <span className="verified-place-tag">Verified Place</span>}
                    {act.description && <p className="activity-desc">{act.description}</p>}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Cost Items */}
      <div className="day-section">
        <div className="section-head-with-total">
          <h4 className="section-mini-heading">Expenditures</h4>
          <span className="day-subtotal-badge">
            Day Subtotal: <strong>{currency} {daySubtotal.toFixed(2)}</strong>
          </span>
        </div>

        {items.length === 0 ? (
          <p className="empty-subtext">No expenditures scheduled for this day</p>
        ) : (
          <div className="day-items-list">
            {items.map((item, itemIdx) => {
              if (item.source === 'api' && item.category === 'flight') {
                return <FlightCard key={itemIdx} item={item} currency={currency} />;
              }
              if (item.source === 'api' && item.category === 'lodging') {
                return <HotelCard key={itemIdx} item={item} currency={currency} />;
              }
              return <ItemRow key={itemIdx} item={item} currency={currency} />;
            })}
          </div>
        )}
      </div>
    </Card>
  );
}
