import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { fetchSiteConfig, type SiteConfig } from '../api/siteConfig'

import { readSnapshot } from '../publicSnapshot'

const DEFAULT: SiteConfig = {
  site_name: 'Race Photos',
  site_tagline: 'Your race, your photos.',
  allow_stripe_promotion_codes: false,
  seo_site_url: window.location.origin,
  seo_default_title: 'Race Photos | Race and Event Photos',
  seo_title_template: '{page} | {site_name}',
  seo_default_description: 'Browse and purchase photographs from running, athletics and sporting events.',
  seo_logo_url: `${window.location.origin}/favicon.svg`,
}

const SiteConfigContext = createContext<SiteConfig & { retryConfig?: () => void }>(DEFAULT)

export function SiteConfigProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<SiteConfig>(() => ({ ...DEFAULT, ...readSnapshot().config }))
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    fetchSiteConfig()
      .then(settings => { if (active) setConfig(previous => ({ ...previous, ...settings })) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [attempt])

  function retryConfig() {
    setFailed(false)
    setAttempt(value => value + 1)
  }

  return (
    <SiteConfigContext.Provider value={failed ? { ...config, retryConfig } : config}>
      {children}
    </SiteConfigContext.Provider>
  )
}

export const useSiteConfig = () => useContext(SiteConfigContext)
