// frontend/tests/fixtures.mjs
// Route-mocked fixtures for visual checks. ONLY used under frontend/tests/

export const FINAL_RESULT_FIXTURE = {
  itinerary: {
    destination: 'Paris',
    currency: 'USD',
    days: [
      {
        day: 1,
        date: '2026-06-01',
        weather: {
          temp_max: 24.5,
          temp_min: 15.2,
          precipitation_prob: 10,
          weathercode: 1,
        },
        activities: [
          { slot: 'morning', name: 'Louvre Museum Guided Tour', xid: 'X_LOUVRE', description: 'Explore classical galleries and the Mona Lisa.' },
          { slot: 'afternoon', name: 'Tuileries Garden Walk', xid: 'X_TUILERIES', description: 'Scenic strolling and sculpture admiring.' },
          { slot: 'evening', name: 'Seine River Cruise', xid: 'X_SEINE', description: 'Twilight illuminated panoramic cruise.' },
        ],
        items: [
          {
            name: 'Delta Air Lines Flight JFK to CDG',
            category: 'flight',
            unit_price: '450.00',
            quantity: 1,
            unit_label: 'ticket',
            per_traveler: true,
            currency: 'USD',
            source: 'api',
            airline: 'Delta Air Lines',
            times: '08:30 JFK → 21:50 CDG',
            stops: 0,
            total_price: '450.00',
            fetched_at: '10:00 AM UTC',
          },
          {
            name: 'Boutique Hotel Le Marais',
            category: 'lodging',
            unit_price: '180.00',
            quantity: 1,
            unit_label: 'night',
            per_traveler: false,
            currency: 'USD',
            source: 'api',
            hotel_name: 'Boutique Hotel Le Marais',
            rating: 4.8,
            address: '12 Rue des Francs-Bourgeois, Paris',
            total_price: '180.00',
            fetched_at: '10:00 AM UTC',
          },
          {
            name: 'Louvre Museum Admission',
            category: 'activity',
            unit_price: '22.00',
            quantity: 1,
            unit_label: 'entry',
            per_traveler: true,
            currency: 'USD',
            source: 'web',
            evidence: {
              url: 'https://louvre.fr/en/visit/hours-admission',
              quote: 'General admission tickets are 22.00 USD for permanent collections.',
            },
          },
        ],
      },
      {
        day: 2,
        date: '2026-06-02',
        weather: {
          temp_max: 22.0,
          temp_min: 14.0,
          precipitation_prob: 25,
          weathercode: 3,
        },
        activities: [
          { slot: 'morning', name: 'Montmartre & Sacré-Cœur', xid: 'X_MONTMARTRE', description: 'Hilltop views and basilica tour.' },
          { slot: 'afternoon', name: 'Musée d Orsay', xid: 'X_ORSAY', description: 'Masterpieces of impressionist art.' },
        ],
        items: [
          {
            name: 'Traditional French Bistro Lunch',
            category: 'food',
            unit_price: '35.00',
            quantity: 1,
            unit_label: 'meal',
            per_traveler: true,
            currency: 'USD',
            source: 'llm_estimate',
          },
          {
            name: 'Metro Day Pass',
            category: 'transport',
            unit_price: '12.00',
            quantity: 1,
            unit_label: 'pass',
            per_traveler: true,
            currency: 'USD',
            source: 'web',
            evidence: {
              url: 'https://ratp.fr/en/tickets/day-pass',
              quote: 'Paris Visite pass zone 1-3 rate is 12.00 USD for one day.',
            },
          },
        ],
      },
    ],
    unpriced: [],
  },
  summary: {
    total: '699.00',
    verified_total: '664.00',
    estimated_total: '35.00',
    by_category: {
      flight: '450.00',
      lodging: '180.00',
      activity: '22.00',
      food: '35.00',
      transport: '12.00',
    },
    by_day: {
      1: '652.00',
      2: '47.00',
    },
    priced_count: 5,
    unpriced_count: 0,
    coverage_pct: '100.00',
  },
  verdict: {
    within_budget: true,
    over_by: '0.00',
    remaining: '801.00',
  },
  trip_id: 'mock-trip-12345',
};

export const PARTLY_UNPRICED_FIXTURE = {
  itinerary: {
    destination: 'Tokyo',
    currency: 'USD',
    days: [
      {
        day: 1,
        date: '2026-07-10',
        weather: {
          temp_max: 28.0,
          temp_min: 21.0,
          precipitation_prob: 5,
          weathercode: 0,
        },
        activities: [
          { slot: 'morning', name: 'Senso-ji Temple', xid: 'X_SENSOJI', description: 'Ancient Buddhist temple in Asakusa.' },
          { slot: 'afternoon', name: 'Akihabara Tech District', xid: 'X_AKIHABARA', description: 'Electronics and pop culture hub.' },
        ],
        items: [
          {
            name: 'Capsule Hotel Shinjuku',
            category: 'lodging',
            unit_price: '75.00',
            quantity: 1,
            unit_label: 'night',
            per_traveler: false,
            currency: 'USD',
            source: 'web',
            evidence: {
              url: 'https://tokyohotels.jp/capsule',
              quote: 'Standard private pod rate is 75.00 USD per night.',
            },
          },
        ],
      },
    ],
    unpriced: [
      {
        name: 'Tsukiji Market Street Seafood Tasting',
        category: 'food',
        reason: 'Market stall vendors do not publish fixed rate sheets online',
      },
      {
        name: 'Tokyo Metro Pass',
        category: 'transport',
        reason: 'Distance-based tap fare requires live transit card balance',
      },
    ],
  },
  summary: {
    total: '75.00',
    verified_total: '75.00',
    estimated_total: '0.00',
    by_category: {
      lodging: '75.00',
    },
    by_day: {
      1: '75.00',
    },
    priced_count: 1,
    unpriced_count: 2,
    coverage_pct: '33.33',
  },
  verdict: {
    within_budget: true,
    over_by: '0.00',
    remaining: '1425.00',
  },
  trip_id: 'mock-trip-tokyo',
};

export const ERROR_FIXTURE = {
  message: "Weather service unavailable for destination 'Atlantis'. Please verify city name and future dates.",
};
