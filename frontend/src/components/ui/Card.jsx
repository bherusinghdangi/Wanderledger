import React from 'react';

export function Card({ children, className = '', as: Component = 'div', ...props }) {
  return (
    <Component className={`ui-card ${className}`} {...props}>
      {children}
    </Component>
  );
}
