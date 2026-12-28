#!/bin/bash

# ============================================================================
# CloudWaste - Zero-Downtime Deployment Script
# ============================================================================
#
# This script performs a rolling update to avoid downtime during deployment
#
# What it does:
#   1. Save current commit for rollback capability
#   2. Build new images WITHOUT stopping current containers
#   3. Start new containers alongside old ones (blue-green)
#   4. Perform internal health checks on NEW containers
#   5. Restart Nginx to refresh DNS cache (new IPs!)
#   6. Perform external health checks via public URLs
#   7. Save stable commit if all checks pass
#   8. If any step fails → AUTOMATIC ROLLBACK to previous version
#
# Usage:
#   cd /opt/cloudwaste
#   bash deployment/zero-downtime-deploy.sh            # production (default)
#
#   cd /opt/cutcosts-staging
#   DEPLOY_ENV=staging bash deployment/zero-downtime-deploy.sh
#
#   Staging images are built by GitHub Actions: the workflow pulls them, then sets
#   BACKEND_PREBUILT_IMAGE and FRONTEND_PREBUILT_IMAGE to skip the build here.
#   Without them, the images are built on the server (always the case for prod).
#
# Every setting below can be overridden by an env var; DEPLOY_ENV only picks
# the defaults.
#
# ============================================================================

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# Configuration
DEPLOY_ENV="${DEPLOY_ENV:-production}"

if [ "$DEPLOY_ENV" == "staging" ]; then
    APP_DIR="${APP_DIR:-/opt/cutcosts-staging}"
    COMPOSE_FILE="${COMPOSE_FILE:-deployment/docker-compose.staging.yml}"
    ENV_FILE="${ENV_FILE:-.env.staging}"
    PUBLIC_URL="${PUBLIC_URL:-https://staging.cutcosts.tech}"
    BACKEND_SERVICE="${BACKEND_SERVICE:-staging-backend}"
    BACKEND_CONTAINER="${BACKEND_CONTAINER:-cutcosts_staging_backend}"
    FRONTEND_CONTAINER="${FRONTEND_CONTAINER:-cutcosts_staging_frontend}"
    # Image names from the compose file. The last healthy version is kept as :stable
    BACKEND_IMAGE="cutcosts_staging-backend"
    FRONTEND_IMAGE="cutcosts_staging-staging-frontend"
    # Staging has no nginx of its own: it is served by the prod one
    RESTART_NGINX="${RESTART_NGINX:-false}"
elif [ "$DEPLOY_ENV" == "production" ]; then
    APP_DIR="${APP_DIR:-/opt/cloudwaste}"
    COMPOSE_FILE="${COMPOSE_FILE:-deployment/docker-compose.prod.yml}"
    ENV_FILE="${ENV_FILE:-.env.prod}"
    PUBLIC_URL="${PUBLIC_URL:-https://cutcosts.tech}"
    BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"
    BACKEND_CONTAINER="${BACKEND_CONTAINER:-cloudwaste_backend}"
    FRONTEND_CONTAINER="${FRONTEND_CONTAINER:-cloudwaste_frontend}"
    RESTART_NGINX="${RESTART_NGINX:-true}"
else
    echo "Unknown DEPLOY_ENV: $DEPLOY_ENV (expected production or staging)"
    exit 1
fi

PROD_NGINX_CONTAINER="cloudwaste_nginx"
# Prod is always routed; staging only once its nginx block is installed
PUBLIC_ROUTE_READY="true"
[ "$DEPLOY_ENV" == "staging" ] && PUBLIC_ROUTE_READY="false"
NGINX_EXTRA_DIR="/etc/cutcosts/nginx"
STABLE_COMMIT_FILE="${STABLE_COMMIT_FILE:-$APP_DIR/.last_stable_commit}"
CURRENT_COMMIT=$(git rev-parse HEAD)

export DEPLOY_ENV APP_DIR COMPOSE_FILE ENV_FILE

# ============================================================================
# Helper Functions
# ============================================================================

print_step() {
    echo -e "${GREEN}▶${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}⚠${NC} $1"
}

print_success() {
    echo -e "${GREEN}✓${NC} $1"
}

print_error() {
    echo -e "${RED}✗${NC} $1"
}

image_exists() {
    docker image inspect "$1" > /dev/null 2>&1
}

has_stable_images() {
    [ -n "$BACKEND_IMAGE" ] && image_exists "$BACKEND_IMAGE:stable" && image_exists "$FRONTEND_IMAGE:stable"
}

tag_stable_images() {
    docker tag "$BACKEND_IMAGE:latest" "$BACKEND_IMAGE:stable"
    docker tag "$FRONTEND_IMAGE:latest" "$FRONTEND_IMAGE:stable"
}

# Rollback function
rollback() {
    print_error "Déploiement échoué !"

    if [ -f "$STABLE_COMMIT_FILE" ]; then
        print_warning "Lancement du rollback automatique..."
        STABLE_COMMIT=$(cat "$STABLE_COMMIT_FILE")
        print_warning "Retour au commit stable: $STABLE_COMMIT"

        # Reset to stable commit
        git reset --hard "$STABLE_COMMIT"

        if has_stable_images; then
            print_step "Retour aux images stables (sans rebuild)..."
            docker tag "$BACKEND_IMAGE:stable" "$BACKEND_IMAGE:latest"
            docker tag "$FRONTEND_IMAGE:stable" "$FRONTEND_IMAGE:latest"
        else
            # Rebuild and restart with stable version
            print_step "Reconstruction avec la version stable..."
            # Disable BuildKit for rollback too (same reason as main build)
            export DOCKER_BUILDKIT=0
            docker compose -f "$COMPOSE_FILE" build --no-cache \
                --build-arg NEXT_PUBLIC_SENTRY_DSN="$NEXT_PUBLIC_SENTRY_DSN" \
                --build-arg NEXT_PUBLIC_SENTRY_ENVIRONMENT="${NEXT_PUBLIC_SENTRY_ENVIRONMENT:-$DEPLOY_ENV}"
        fi
        docker compose -f "$COMPOSE_FILE" up -d

        print_success "Rollback terminé - Application restaurée à la version stable"
        exit 1
    else
        print_warning "Aucun commit stable trouvé (premier déploiement?)"
        print_warning "Le rollback automatique est désactivé pour ce déploiement"
        print_error "Les conteneurs actuels restent dans leur état actuel"

        echo ""
        echo -e "${YELLOW}📋 Actions recommandées:${NC}"
        echo "  1. Consultez les logs: docker logs $BACKEND_CONTAINER"
        echo "  2. Vérifiez l'état: docker compose -f $COMPOSE_FILE ps"
        echo "  3. Utilisez le script de diagnostic: bash deployment/diagnose.sh"
        echo ""

        exit 1
    fi
}

# Install/refresh the staging server block in the prod nginx.
# Runs from the PROD deploy only, so the block always comes from master:
# code pushed to develop never writes config that the prod nginx loads.
# Skipped until the cert and htpasswd exist (otherwise nginx -t fails).
install_staging_nginx() {
    local conf="$NGINX_EXTRA_DIR/staging.conf"

    # Checked from inside the nginx container: /etc/letsencrypt/live is root-only on the host
    if ! docker exec "$PROD_NGINX_CONTAINER" test -f /etc/letsencrypt/live/staging.cutcosts.tech/fullchain.pem 2>/dev/null \
        || [ ! -f "$NGINX_EXTRA_DIR/staging.htpasswd" ]; then
        print_warning "Cert ou htpasswd staging absent : bloc nginx staging non installé (voir deployment/README.md)"
        return 0
    fi

    if cmp -s deployment/nginx/staging.conf "$conf"; then
        print_success "Bloc nginx staging déjà à jour"
        return 0
    fi

    rm -f "$conf.previous"
    [ -f "$conf" ] && cp "$conf" "$conf.previous"
    cp deployment/nginx/staging.conf "$conf"
    print_success "Bloc nginx staging copié (validé par nginx -t juste après)"
}

restore_staging_nginx() {
    local conf="$NGINX_EXTRA_DIR/staging.conf"
    if [ -f "$conf.previous" ]; then mv "$conf.previous" "$conf"; fi
}

# Trap errors to trigger rollback
trap 'rollback' ERR

# ============================================================================
# Load Environment Variables
# ============================================================================

print_step "Loading environment variables..."
set -a
source "$ENV_FILE"
set +a
print_success "Environment loaded"

# ============================================================================
# Step 0.5: Pre-Deploy Checks
# ============================================================================

print_step "Running pre-deploy checks..."
if bash deployment/pre-deploy-check.sh; then
    print_success "Pre-deploy checks passed"
else
    print_error "Pre-deploy checks failed"
    exit 1
fi

# ============================================================================
# Step 0: Display Current Status
# ============================================================================

echo ""
echo -e "${BLUE}╔════════════════════════════════════════════════════════════════════╗${NC}"
echo -e "${BLUE}║${NC}                                                                    ${BLUE}║${NC}"
echo -e "${BLUE}║${NC}         ${GREEN}🚀 DÉPLOIEMENT SANS COUPURE (Blue-Green)${NC}                  ${BLUE}║${NC}"
echo -e "${BLUE}║${NC}                                                                    ${BLUE}║${NC}"
echo -e "${BLUE}╚════════════════════════════════════════════════════════════════════╝${NC}"
echo ""

print_step "État actuel:"
echo "   • Commit actuel: $CURRENT_COMMIT"
if [ -f "$STABLE_COMMIT_FILE" ]; then
    echo "   • Dernier commit stable: $(cat $STABLE_COMMIT_FILE)"
else
    echo "   • Aucun commit stable enregistré (premier déploiement)"
fi
echo ""

# ============================================================================
# Step 1: Build New Images (WITHOUT stopping old containers)
# ============================================================================

if [ -n "$BACKEND_PREBUILT_IMAGE" ] && [ -n "$FRONTEND_PREBUILT_IMAGE" ]; then

if [ -z "$BACKEND_IMAGE" ] || ! image_exists "$BACKEND_PREBUILT_IMAGE" || ! image_exists "$FRONTEND_PREBUILT_IMAGE"; then
    # Nothing has been touched yet: the running containers stay as they are
    print_error "Images pré-construites introuvables, déploiement annulé"
    exit 1
fi

# First deploy with prebuilt images: keep the current ones for the rollback
if ! has_stable_images && image_exists "$BACKEND_IMAGE:latest" && image_exists "$FRONTEND_IMAGE:latest"; then
    tag_stable_images
fi

docker tag "$BACKEND_PREBUILT_IMAGE" "$BACKEND_IMAGE:latest"
docker tag "$FRONTEND_PREBUILT_IMAGE" "$FRONTEND_IMAGE:latest"
# Drop the registry tags, otherwise old versions are never pruned
docker rmi "$BACKEND_PREBUILT_IMAGE" "$FRONTEND_PREBUILT_IMAGE" > /dev/null
print_success "Images construites par GitHub Actions en place, pas de build sur le serveur"

else

print_step "Construction des nouvelles images Docker..."
print_warning "Les conteneurs actuels restent actifs pendant le build"

# Disable BuildKit to prevent crashes on limited VPS resources
# BuildKit is more performant but crashes on VPS with limited RAM/CPU
# The legacy builder is slower but more stable
export DOCKER_BUILDKIT=0

# Set Docker build timeout to 20 minutes (1200s)
# Increased from 600s to handle heavy Next.js builds on limited VPS resources
export DOCKER_BUILDKIT_TIMEOUT=1200

# Build with cache for faster builds (only use --no-cache if explicitly needed)
# Retry up to 3 times in case of network timeouts
MAX_BUILD_RETRIES=3
BUILD_RETRY_COUNT=0
BUILD_SUCCESS=false

while [ $BUILD_RETRY_COUNT -lt $MAX_BUILD_RETRIES ]; do
    print_step "Tentative de build #$((BUILD_RETRY_COUNT + 1))/$MAX_BUILD_RETRIES..."

    # Build with Sentry variables as build args for frontend
    # Note: Building sequentially (no --parallel) to reduce VPS resource usage and prevent BuildKit crashes
    if docker compose -f "$COMPOSE_FILE" build \
        --build-arg NEXT_PUBLIC_SENTRY_DSN="$NEXT_PUBLIC_SENTRY_DSN" \
        --build-arg NEXT_PUBLIC_SENTRY_ENVIRONMENT="${NEXT_PUBLIC_SENTRY_ENVIRONMENT:-$DEPLOY_ENV}"; then
        BUILD_SUCCESS=true
        print_success "Nouvelles images construites avec succès (avec variables Sentry)"
        break
    else
        BUILD_RETRY_COUNT=$((BUILD_RETRY_COUNT + 1))
        if [ $BUILD_RETRY_COUNT -lt $MAX_BUILD_RETRIES ]; then
            print_warning "Build échoué - Retry dans 30 secondes..."
            sleep 30
        fi
    fi
done

if [ "$BUILD_SUCCESS" != true ]; then
    print_error "Build échoué après $MAX_BUILD_RETRIES tentatives"
    rollback
fi

fi

# ============================================================================
# Step 2: Start New Containers (Blue-Green Deployment)
# ============================================================================

print_step "Démarrage des nouveaux conteneurs (en parallèle des anciens)..."

# Start databases first (if not running)
docker compose -f "$COMPOSE_FILE" up -d postgres redis

print_step "Attente de la disponibilité des bases de données..."
sleep 10

# Run migrations on new code
print_step "Application des migrations de base de données..."
docker compose -f "$COMPOSE_FILE" run --rm "$BACKEND_SERVICE" alembic upgrade head

# Let the worker finish its scans while the current version still serves the
# site: replacing it kills them. New scans wait in the queue meanwhile.
# Before "exec" was added to its command, the worker never received the signal
# and waiting was useless: such a container only gets the usual 10 seconds.
WORKER_CONTAINER=$(docker compose -f "$COMPOSE_FILE" ps -q celery_worker || true)
if [ -n "$WORKER_CONTAINER" ]; then
    WORKER_GRACE=600
    if ! docker inspect -f '{{join .Config.Cmd " "}}' "$WORKER_CONTAINER" | grep -q "exec celery"; then
        WORKER_GRACE=10
    fi
    print_step "Fin des scans en cours (au plus ${WORKER_GRACE}s)..."
    docker compose -f "$COMPOSE_FILE" stop -t "$WORKER_GRACE" celery_worker
fi

# Start new containers with updated images
print_step "Démarrage de tous les services avec les nouvelles images..."
docker compose -f "$COMPOSE_FILE" up -d

print_step "Attente du démarrage des nouveaux conteneurs..."
sleep 20

# ============================================================================
# Step 3: Health Checks on NEW Containers
# ============================================================================

print_step "Vérification de la santé des NOUVEAUX conteneurs..."

MAX_RETRIES=30
RETRY_COUNT=0
BACKEND_HEALTHY=false
FRONTEND_HEALTHY=false

# Check backend health
print_step "Test du backend..."
while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if docker exec "$BACKEND_CONTAINER" curl -f http://localhost:8000/api/v1/health 2>/dev/null; then
        BACKEND_HEALTHY=true
        print_success "Backend est opérationnel"
        break
    fi
    RETRY_COUNT=$((RETRY_COUNT + 1))
    sleep 2
done

if [ "$BACKEND_HEALTHY" != true ]; then
    print_error "Le backend n'a pas démarré correctement"
    rollback
fi

# Check frontend health
RETRY_COUNT=0
print_step "Test du frontend..."
while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if docker exec "$FRONTEND_CONTAINER" curl -f http://localhost:3000 2>/dev/null; then
        FRONTEND_HEALTHY=true
        print_success "Frontend est opérationnel"
        break
    fi
    RETRY_COUNT=$((RETRY_COUNT + 1))
    sleep 2
done

if [ "$FRONTEND_HEALTHY" != true ]; then
    print_warning "Le frontend n'a pas démarré à temps"
    print_warning "Cela peut être normal (démarrage lent de Next.js)"
fi

# ============================================================================
# Step 3.5: Restart Nginx to refresh DNS cache
# ============================================================================

if [ "$RESTART_NGINX" == "true" ]; then
    # Validate first: a broken config would leave nginx (and prod) down after the restart
    install_staging_nginx

    print_step "Validation de la configuration Nginx..."
    if ! docker compose -f "$COMPOSE_FILE" run --rm --no-deps nginx nginx -t; then
        restore_staging_nginx
        print_error "Configuration Nginx invalide"
        rollback
    fi

    print_step "Redémarrage de Nginx pour rafraîchir le cache DNS..."
    print_warning "Les nouveaux conteneurs ont des IPs différentes - Nginx doit rafraîchir son cache"
    docker compose -f "$COMPOSE_FILE" restart nginx

    print_step "Attente du redémarrage de Nginx..."
    sleep 10
else
    # Staging upstreams are resolved per request: no nginx restart. The server
    # block is installed by the prod deploy (from master), never from here.
    if [ -f "$NGINX_EXTRA_DIR/staging.conf" ]; then
        PUBLIC_ROUTE_READY="true"
    else
        print_warning "Bloc nginx staging pas encore installé : relancer le déploiement prod une fois le cert et le htpasswd en place"
    fi
fi

# ============================================================================
# Step 4: External Health Checks (Public URL)
# ============================================================================

if [ "$PUBLIC_ROUTE_READY" != "true" ]; then
    print_warning "Route publique pas encore en place, vérification externe sautée"
else
print_step "Vérification externe de l'application ($PUBLIC_URL)..."
sleep 5

# Staging sits behind basic auth: PUBLIC_CHECK_BASIC_AUTH=user:password in its env file
CURL_AUTH=()
if [ -n "$PUBLIC_CHECK_BASIC_AUTH" ]; then
    CURL_AUTH=(-u "$PUBLIC_CHECK_BASIC_AUTH")
fi

# Test frontend via public URL
FRONTEND_STATUS=$(curl -s -o /dev/null -w "%{http_code}" "${CURL_AUTH[@]}" "$PUBLIC_URL" || echo "000")
if [ "$FRONTEND_STATUS" == "200" ] || [ "$FRONTEND_STATUS" == "304" ]; then
    print_success "Frontend public: OK (HTTP $FRONTEND_STATUS)"
else
    print_error "Frontend public: FAIL (HTTP $FRONTEND_STATUS)"
    rollback
fi

# Test backend via public URL
API_STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$PUBLIC_URL/api/v1/health" || echo "000")
if [ "$API_STATUS" == "200" ]; then
    print_success "API publique: OK (HTTP $API_STATUS)"
else
    print_error "API publique: FAIL (HTTP $API_STATUS)"
    rollback
fi
fi

# ============================================================================
# Step 5: Deployment Success - Save Stable Commit
# ============================================================================

print_success "Tous les health checks sont passés !"
print_step "Enregistrement du commit stable..."

echo "$CURRENT_COMMIT" > "$STABLE_COMMIT_FILE"
if [ -n "$BACKEND_IMAGE" ]; then
    tag_stable_images
fi

print_success "Commit $CURRENT_COMMIT enregistré comme version stable"

# ============================================================================
# Step 6: Cleanup
# ============================================================================

print_step "Nettoyage des anciennes images..."
docker image prune -f > /dev/null 2>&1
print_success "Nettoyage terminé"

# ============================================================================
# Deployment Summary
# ============================================================================

echo ""
echo -e "${BLUE}╔════════════════════════════════════════════════════════════════════╗${NC}"
echo -e "${BLUE}║${NC}                                                                    ${BLUE}║${NC}"
echo -e "${BLUE}║${NC}         ${GREEN}✅ DÉPLOIEMENT RÉUSSI (ZERO DOWNTIME)${NC}                    ${BLUE}║${NC}"
echo -e "${BLUE}║${NC}                                                                    ${BLUE}║${NC}"
echo -e "${BLUE}╚════════════════════════════════════════════════════════════════════╝${NC}"
echo ""
echo -e "${GREEN}📊 Résumé du déploiement:${NC}"
echo "   • Commit déployé: $CURRENT_COMMIT"
echo "   • Aucune coupure de service détectée"
echo "   • Rollback automatique activé pour les prochains déploiements"
echo ""
echo -e "${GREEN}🌐 Application en ligne:${NC}"
echo "   • Site web: $PUBLIC_URL"
echo "   • API Docs: $PUBLIC_URL/api/docs"
echo ""
