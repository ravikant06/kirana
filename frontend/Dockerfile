# Kirana frontend image (Stage 10, A3).
#
# Build:  docker build -t kirana-frontend:dev frontend/
#
# Two stages: Node builds the React app into plain static files, then nginx serves them.
# Node, node_modules and the source never ship; the image is nginx + a dist/ folder.

# ---- 1. build: React → static files (dist/) -------------------------------------------
FROM node:22-alpine AS build
WORKDIR /src
# package files first: `npm ci` only re-runs when dependencies change, not on every code edit.
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# ---- 2. runtime: nginx serves dist/ and forwards /api and /ai --------------------------
FROM nginx:1.27-alpine
COPY --from=build /src/dist /usr/share/nginx/html
# The official nginx image fills ${...} in /etc/nginx/templates/*.template from environment
# variables when the container starts, and writes the result to /etc/nginx/conf.d/.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template

# Where /api and /ai go. Defaults suit a container on the Mac with the backend and kirana-ai
# running on the Mac; compose and Kubernetes override them with service names.
ENV BACKEND_URL=http://host.docker.internal:8080 \
    AI_URL=http://host.docker.internal:8000

EXPOSE 80
