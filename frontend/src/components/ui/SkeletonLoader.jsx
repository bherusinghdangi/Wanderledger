import React from 'react';

export function SkeletonLoader() {
  return (
    <div className="skeleton-container" aria-label="Loading itinerary..." aria-busy="true">
      <div className="skeleton-card skeleton-banner">
        <div className="skeleton-shimmer"></div>
        <div className="skeleton-line skeleton-title"></div>
        <div className="skeleton-line skeleton-sub"></div>
      </div>
      <div className="skeleton-grid">
        <div className="skeleton-card skeleton-day">
          <div className="skeleton-shimmer"></div>
          <div className="skeleton-line skeleton-badge"></div>
          <div className="skeleton-line skeleton-block"></div>
          <div className="skeleton-line skeleton-row"></div>
        </div>
        <div className="skeleton-card skeleton-day">
          <div className="skeleton-shimmer"></div>
          <div className="skeleton-line skeleton-badge"></div>
          <div className="skeleton-line skeleton-block"></div>
          <div className="skeleton-line skeleton-row"></div>
        </div>
      </div>
    </div>
  );
}
