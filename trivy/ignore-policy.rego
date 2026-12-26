package trivy

import rego.v1

default ignore := false

# Only the verified final backend image can receive a scoped scan copy.
backend_scope := "disabled"  # backend-image: disabled

# CVE-2026-91094, Debian tracker: https://security-tracker.debian.org/tracker/CVE-2026-91094
# See docs/security/CVE-2026-91094-dpkg.md. Remove when a fix is available.
# Review-by: 2027-01-15
# Suppression expires: 2027-01-15
ignore if {
    backend_scope in {"dpkg", "dpkg-glibc"}
    input.VulnerabilityID == "CVE-2026-91094"
    input.PkgName == "dpkg"
    input.PkgID == "dpkg@1.21.23"
    input.InstalledVersion == "1.21.23"
    input.PkgIdentifier.PURL == "pkg:deb/debian/dpkg@1.21.23?arch=amd64&distro=debian-12.15"
    input.Layer.DiffID == "sha256:81f823b9617547261c907396f63f770deaa554748ff739bedfa650e3bb74595a"
    input.DataSource.ID == "debian"
    input.DataSource.Name == "Debian Security Tracker"
    input.DataSource.URL == "https://salsa.debian.org/security-tracker-team/security-tracker"
    input.Severity == "HIGH"
    input.Status == "fix_deferred"
    object.get(input, "FixedVersion", "") == ""
    time.now_ns() < time.parse_rfc3339_ns("2027-01-16T00:00:00Z")
}

# https://security-tracker.debian.org/tracker/CVE-2026-146838
# See docs/security/CVE-2026-146838-glibc.md. Remove on the first applicable fix.
ignore if {
    backend_scope == "dpkg-glibc"
    input.VulnerabilityID == "CVE-2026-146838"
    input.PkgName in {"libc-bin", "libc6"}
    input.InstalledVersion == "2.36-9+deb12u15"
    input.PkgID == concat("", [input.PkgName, "@2.36-9+deb12u15"])
    input.PkgIdentifier.PURL == concat("", ["pkg:deb/debian/", input.PkgName, "@2.36-9%2Bdeb12u15?arch=amd64&distro=debian-12.15"])
    input.DataSource.ID == "debian"
    input.DataSource.Name == "Debian Security Tracker"
    input.DataSource.URL == "https://salsa.debian.org/security-tracker-team/security-tracker"
    input.Severity == "HIGH"
    input.Status == "affected"
    object.get(input, "FixedVersion", "") == ""
    time.now_ns() < time.parse_rfc3339_ns("2027-01-22T00:00:00Z")
}
