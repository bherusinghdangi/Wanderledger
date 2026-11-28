FROM node:20-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
ARG VITE_API_URL=http://localhost:5000
ENV VITE_API_URL=${VITE_API_URL}
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 5173
# Configure nginx port to 5173
RUN sed -i 's/80/5173/g' /etc/nginx/conf.d/default.conf

CMD ["nginx", "-g", "daemon off;"]
