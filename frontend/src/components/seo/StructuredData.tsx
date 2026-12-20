/**
 * StructuredData Component
 *
 * Provides JSON-LD structured data for SEO using Schema.org vocabulary.
 * Helps search engines understand the content and context of CutCosts.
 */

interface StructuredDataProps {
  type?: 'website' | 'organization' | 'software' | 'all';
}

export function StructuredData({ type = 'all' }: StructuredDataProps) {
  const baseUrl = 'https://cloudwaste.com';

  // Organization Schema
  const organizationSchema = {
    '@context': 'https://schema.org',
    '@type': 'Organization',
    name: 'CutCosts',
    url: baseUrl,
    logo: `${baseUrl}/icon-512.png`,
    description: 'Find unused and oversized AWS resources and see what they cost you.',
    foundingDate: '2024',
    contactPoint: {
      '@type': 'ContactPoint',
      contactType: 'Customer Support',
      email: 'privacy@cloudwaste.com',
      availableLanguage: ['en'],
    },
    sameAs: [
      // Add social media links when available
      // 'https://twitter.com/cloudwaste',
      // 'https://linkedin.com/company/cloudwaste',
      // 'https://github.com/cloudwaste',
    ],
  };

  // Website Schema
  const websiteSchema = {
    '@context': 'https://schema.org',
    '@type': 'WebSite',
    name: 'CutCosts',
    url: baseUrl,
    description: 'Find unused and oversized AWS resources and see what they cost you',
    potentialAction: {
      '@type': 'SearchAction',
      target: {
        '@type': 'EntryPoint',
        urlTemplate: `${baseUrl}/dashboard/resources?search={search_term_string}`,
      },
      'query-input': 'required name=search_term_string',
    },
  };

  // SoftwareApplication Schema
  const softwareSchema = {
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: 'CutCosts',
    applicationCategory: 'BusinessApplication',
    operatingSystem: 'Web',
    offers: {
      '@type': 'Offer',
      price: '0',
      priceCurrency: 'USD',
      availability: 'https://schema.org/InStock',
      description: 'Free plan with unlimited scans',
    },
    description: 'CutCosts helps businesses find unused and oversized AWS resources, using CloudWatch metrics, and shows what they cost.',
    featureList: [
      'AWS support',
      'CloudWatch-based usage analysis',
      'Cost estimate per resource',
      'Read-only access',
    ],
    screenshot: `${baseUrl}/og-image.png`,
  };

  const schemas = [];
  if (type === 'all' || type === 'organization') schemas.push(organizationSchema);
  if (type === 'all' || type === 'website') schemas.push(websiteSchema);
  if (type === 'all' || type === 'software') schemas.push(softwareSchema);

  return (
    <>
      {schemas.map((schema, index) => (
        <script
          key={index}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(schema) }}
        />
      ))}
    </>
  );
}
