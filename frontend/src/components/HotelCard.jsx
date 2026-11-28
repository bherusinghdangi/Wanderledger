import React from 'react';
import { Hotel, Star, MapPin } from 'lucide-react';
import { Badge } from './ui/Badge';
import { Card } from './ui/Card';

export function HotelCard({ item, currency = 'USD' }) {
  // Render ONLY for items whose source is "api" and whose category is lodging
  if (!item || item.source !== 'api' || item.category !== 'lodging') {
    return null;
  }

  const { hotel_name, name, rating, address, total_price, fetched_at } = item;

  return (
    <Card className="flight-hotel-card hotel-card">
      <div className="fh-header">
        <div className="fh-title-wrap">
          <Hotel size={16} className="icon-cerulean" />
          <strong className="fh-name">{hotel_name || name || 'Hotel'}</strong>
        </div>
        <Badge variant="live" />
      </div>

      <div className="fh-details-grid">
        {rating && (
          <div className="fh-detail-item">
            <Star size={13} className="text-warning" />
            <span>{rating} / 5</span>
          </div>
        )}
        {address && (
          <div className="fh-detail-item">
            <MapPin size={13} className="text-muted" />
            <span className="truncate">{address}</span>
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
