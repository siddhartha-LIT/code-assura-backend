"""Versioned compliance-framework references mapped to Orvion policy controls.

The catalog contains identifiers and links, not copyrighted control text. Coverage
means that Orvion governance evidence is mapped; it is never certification.
"""

CATALOG_VERSION = "2026.1"
BASELINE_POLICY_KEYS = (
    "security.baseline",
    "supply-chain.sbom",
    "supply-chain.license",
    "architecture.approved",
    "operations.readiness",
)


def _framework(key, name, version, authority, reference_url, references):
    return {
        "key": key,
        "name": name,
        "version": version,
        "catalog_version": CATALOG_VERSION,
        "authority": authority,
        "reference_url": reference_url,
        "policy_keys": list(BASELINE_POLICY_KEYS),
        "references": references,
        "disclaimer": (
            "Orvion reports mapped evidence coverage only; this is not a "
            "compliance or certification determination."
        ),
    }


FRAMEWORKS = {
    item["key"]: item
    for item in (
        _framework(
            "HIPAA",
            "HIPAA Security Rule",
            "45 CFR Part 164 Subpart C",
            "U.S. Department of Health & Human Services",
            "https://www.hhs.gov/hipaa/for-professionals/security/laws-regulations/",
            ["45 CFR 164.308", "45 CFR 164.310", "45 CFR 164.312"],
        ),
        _framework(
            "SOC2",
            "SOC 2 Trust Services Criteria",
            "2017 TSC with 2022 points of focus",
            "AICPA",
            "https://www.aicpa-cima.com/resources/landing/system-and-organization-controls-soc-suite-of-services",
            ["Trust Services Criteria"],
        ),
        _framework(
            "ISO27001",
            "ISO/IEC 27001",
            "ISO/IEC 27001:2022",
            "ISO/IEC",
            "https://www.iso.org/standard/27001",
            ["ISO/IEC 27001:2022"],
        ),
        _framework(
            "GDPR",
            "General Data Protection Regulation",
            "Regulation (EU) 2016/679",
            "European Union",
            "https://eur-lex.europa.eu/eli/reg/2016/679/oj",
            ["Article 5", "Article 25", "Article 32", "Article 33"],
        ),
        _framework(
            "PCIDSS",
            "PCI Data Security Standard",
            "PCI DSS v4.0.1",
            "PCI Security Standards Council",
            "https://www.pcisecuritystandards.org/document_library/",
            ["PCI DSS Requirements 3, 4, 6, 8, 10, 11, 12"],
        ),
        _framework(
            "NISTCSF",
            "NIST Cybersecurity Framework",
            "CSF 2.0",
            "NIST",
            "https://www.nist.gov/cyberframework",
            ["GV", "ID", "PR", "DE", "RS", "RC"],
        ),
        _framework(
            "DORA",
            "Digital Operational Resilience Act",
            "Regulation (EU) 2022/2554",
            "European Union",
            "https://eur-lex.europa.eu/eli/reg/2022/2554/oj",
            ["Articles 5-16", "Articles 17-23", "Articles 24-27"],
        ),
    )
}


def catalog():
    return tuple(FRAMEWORKS[key] for key in sorted(FRAMEWORKS))


def framework(key: str):
    return FRAMEWORKS.get(key.upper())
