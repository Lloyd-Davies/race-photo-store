from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_db
from photostore.config import settings
from photostore.pricing import get_app_settings

router = APIRouter(prefix="/api", tags=["config"])


@router.get("/config")
def get_site_config(db: Session = Depends(get_db)) -> dict:
    """Public endpoint — returns branding/display settings for the frontend.

    Changing SITE_NAME or SITE_TAGLINE on the server only requires restarting
    the api container; no image rebuild is needed.
    """
    app_settings = get_app_settings(db)
    return {**public_branding(), "allow_stripe_promotion_codes": app_settings.allow_stripe_promotion_codes}


def public_branding() -> dict:
    return {
        "support_email": settings.SUPPORT_EMAIL or None,
        "site_name": settings.SITE_NAME,
        "site_tagline": settings.SITE_TAGLINE,
        "seo_site_url": settings.SEO_SITE_URL,
        "seo_default_title": settings.SEO_DEFAULT_TITLE,
        "seo_title_template": settings.SEO_TITLE_TEMPLATE,
        "seo_default_description": settings.SEO_DEFAULT_DESCRIPTION,
        "seo_logo_url": settings.SEO_LOGO_URL,
    }
