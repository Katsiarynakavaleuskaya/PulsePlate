# frozen_string_literal: true

require 'tmpdir'
require_relative '../scripts/ci/check_rubyzip_fastlane'

# This native, stdlib-only fixture suite belongs to the Ruby-enabled CI job, not pytest.
module RubyzipFastlaneFixtures
  FORK = 'https://github.com/Katsiarynakavaleuskaya/fastlane.git'
  REVISION = '1ac01395d37bf7e6b88b3d0bcba5f84af841fcbc'

  def self.replace_once(text, original, replacement)
    literal = Regexp.new(Regexp.escape(original))
    raise "Expected one fixture fragment: #{original.inspect}" unless text.scan(literal).length == 1
    raise "Unchanged fixture fragment: #{original.inspect}" if original == replacement

    text.sub(literal) { replacement }
  end

  def self.fixture(version = '3.9.0', suffix_version = '7.0.5', addressable: ['2.10.0'])
    manifest = <<~GEMFILE
      source "https://rubygems.org"
      gem "CFPropertyList", "= 3.0.8"
      gem "fastlane", "= 2.237.0", git: "#{FORK}", ref: "#{REVISION}"
      gem "public_suffix", "< 8"
      gem "rubyzip", "= #{version}"
    GEMFILE
    lock = <<~LOCK
      GIT
        remote: #{FORK}
        revision: #{REVISION}
        ref: #{REVISION}
        specs:
          fastlane (2.237.0)
            CFPropertyList (>= 2.3, < 5.0.0)
            addressable (>= 2.9.0, < 3.0.0)
            bundler (>= 2.4.0, < 5.0.0)
            excon (>= 0.71.0, < 2.0.0)
            json (< 3.0.0)
            jwt (>= 2.10.3, < 4)
            rubyzip (>= 3.4.0, < 4.0.0)

      GEM
        remote: https://rubygems.org/
        specs:
          CFPropertyList (3.0.8)
          excon (1.12.0)
          json (2.19.9)
          jwt (3.2.0)
          public_suffix (#{suffix_version})
          rubyzip (#{version})

      PLATFORMS
        ruby

      DEPENDENCIES
        CFPropertyList (= 3.0.8)
        fastlane (= 2.237.0)!
        public_suffix (< 8)
        rubyzip (= #{version})

      BUNDLED WITH
         2.4.22
    LOCK
    rendered = addressable.map { |row| "    addressable (#{row})\n      public_suffix (>= 2.0.2, < 8.0)\n" }.join
    anchor = "    CFPropertyList (3.0.8)\n"
    lock = replace_once(lock, anchor, anchor + rendered) unless rendered.empty?
    if addressable.any? { |row| row.end_with?('-x86_64-linux') }
      lock = replace_once(lock, "PLATFORMS\n  ruby\n", "PLATFORMS\n  ruby\n  x86_64-linux\n")
    end
    [manifest, lock]
  end

  def self.check_case(name, manifest, lock, surfaces, accepted: false, expected_hold: nil)
    File.write('Gemfile', manifest)
    begin
      report = RubyzipFastlaneGuard.check(manifest, lock, surfaces)
    rescue RubyzipFastlaneGuard::Hold, Bundler::LockfileError, Gem::Requirement::BadRequirementError => error
      raise "#{name}: valid fixture rejected (#{error.message})" if accepted
      observed = error.is_a?(Bundler::LockfileError) ? (error.cause&.message || error.message) : error.message
      if expected_hold && observed != expected_hold
        raise "#{name}: expected #{expected_hold}, observed #{observed}"
      end
      return nil
    ensure
      raise "#{name}: Gemfile was evaluated" if File.exist?('forbidden-side-effect')
    end
    raise "#{name}: invalid fixture accepted" unless accepted
    report
  end

  # These observations are independent of graph rejection order for overlapping ranges.
  RUBYZIP_BOUNDARIES = {
    'CVE-2017-5946' => [%w[1.2.0], %w[1.2.1]],
    'CVE-2018-1000544' => [%w[1.2.1], %w[1.2.2]],
    'CVE-2019-16892' => [%w[1.2.9], %w[1.3.0]],
    'CVE-2026-85396' => [%w[3.3.9], %w[3.4.0]],
    'GHSA-3q5q-f79q-7hr2-withdrawn-duplicate-of-CVE-2017-5946' => [%w[1.2.0], %w[1.2.1]],
    'GHSA-fmhr-2h97-2qjq' => [%w[0.0.1 3.7.0 3.7.1 3.8.9], %w[3.9.0 3.9.1]],
    'GHSA-52ff-mjh2-chm5' => [%w[3.1.0 3.7.0], %w[3.0.9 3.7.1 3.9.0]],
    'GHSA-8r6w-687c-6m4x' => [%w[0.0.1 3.0.9 3.7.0], %w[3.7.1 3.9.0]]
  }.freeze
  ADDRESSABLE_BOUNDARIES = {
    'GHSA-cwmp-x65r-27fv' => [%w[2.4.0 2.9.1 2.9.2], %w[2.3.9 2.9.3 2.10.0]],
    'GHSA-qg8x-qm93-fw27' => [%w[2.1.2 2.9.1 2.9.2], %w[2.1.1 2.9.3 2.10.0]],
    'GHSA-c7j3-jq7p-v3pr' => [%w[2.3.5 2.9.1 2.9.2], %w[2.3.4 2.9.3 2.10.0]],
    'GHSA-v6hg-69pc-4f3f' => [%w[2.0.0 2.9.1 2.9.2], %w[1.9.9 2.9.3 2.10.0]],
    'GHSA-qrq6-rcpx-pmm6' => [%w[2.0.0 2.9.1 2.9.2], %w[1.9.9 2.9.3 2.10.0]],
    'GHSA-mrrj-5mhw-rcf2' => [%w[2.2.5 2.9.1 2.9.2], %w[2.2.4 2.9.3 2.10.0]],
    'GHSA-x378-rg7m-2c49' => [%w[2.0.0 2.9.1 2.9.2], %w[1.9.9 2.9.3 2.10.0]],
    'GHSA-h78h-gj97-g737' => [%w[2.9.1 2.9.2], %w[2.9.0 2.9.3 2.10.0]],
    'GHSA-xj9m-f88p-5j38' => [%w[2.3.0 2.9.1 2.9.2], %w[2.2.9 2.9.3 2.10.0]],
    'GHSA-xfg6-27c4-wr4r' => [%w[2.3.0 2.9.1 2.9.2], %w[2.2.9 2.9.3 2.10.0]],
    'GHSA-grhv-8jgq-r74x' => [%w[2.3.0 2.9.1 2.9.2], %w[2.2.9 2.9.3 2.10.0]],
    'GHSA-jrfq-gw62-2f3j' => [%w[2.9.1 2.9.2], %w[2.9.0 2.9.3 2.10.0]],
    'GHSA-q5vw-6v74-fg2g' => [%w[2.3.0 2.9.1 2.9.2], %w[2.2.9 2.9.3 2.10.0]],
    'GHSA-fccw-gx6q-mh6c' => [%w[2.0.0 2.9.1 2.9.2], %w[1.9.9 2.9.3 2.10.0]],
    'GHSA-9crm-g4mf-wc5j' => [%w[2.0.0 2.9.0], %w[1.9.9 2.9.1]],
    'GHSA-539f-xcgw-2gjg' => [%w[2.0.0 2.9.0], %w[1.9.9 2.9.1]],
    'GHSA-qq38-m9mg-xjj5' => [%w[0.0.1 2.9.0], %w[2.9.1]],
    'GHSA-j82w-28jv-3pmj' => [%w[2.3.0 2.9.0], %w[2.2.9 2.9.1]],
    'GHSA-9f42-57jx-vpp3' => [%w[2.3.0 2.9.0], %w[2.2.9 2.9.1]],
    'GHSA-8gmh-2hhj-2hv9' => [%w[2.2.5 2.9.0], %w[2.2.4 2.9.1]],
    'GHSA-h27x-rffw-24p4' => [%w[2.3.0 2.8.9], %w[2.2.9 2.9.0]],
    'GHSA-jxhc-q857-3j6g' => [%w[2.3.0 2.7.0], %w[2.2.9 2.7.1]]
  }.freeze

  def self.check_boundaries(name, ranges, boundaries)
    raise "#{name} advisory inventory differs" unless ranges.keys == boundaries.keys

    boundaries.each do |advisory, (inside, outside)|
      require_range = ranges.fetch(advisory)
      unless inside.all? { |v| require_range.satisfied_by?(Gem::Version.new(v)) } &&
             outside.none? { |v| require_range.satisfied_by?(Gem::Version.new(v)) }
        raise "#{advisory}: #{name} boundary differs"
      end
    end
  end

  def self.rubyzip_controls
    check_boundaries('RubyZip', RubyzipFastlaneGuard::RUBYZIP_AFFECTED, RUBYZIP_BOUNDARIES)
    surfaces = ['ios/Gemfile', 'ios/Gemfile.lock']
    latest = 'rubyzip_advisory_postcondition_failed:GHSA-fmhr-2h97-2qjq'
    overlap = "#{latest},GHSA-52ff-mjh2-chm5,GHSA-8r6w-687c-6m4x"
    affected = {
      '3.4.0' => overlap, '3.4.1' => overlap, '3.7.0' => overlap,
      '3.7.1' => latest, '3.8.0' => latest, '3.8.9' => latest
    }
    affected.each do |version, diagnostic|
      check_case(version, *fixture(version), surfaces, expected_hold: diagnostic)
    end
    manifest, lock = fixture
    lock = lock.sub("PLATFORMS\n  ruby\n", "PLATFORMS\n  ruby\n  x86_64-linux\n")
    mixed = lock.sub("    rubyzip (3.9.0)\n", "    rubyzip (3.9.0)\n    rubyzip (3.8.0-x86_64-linux)\n")
    check_case('mixed-platform-pins', manifest, mixed, surfaces, expected_hold: 'rubyzip_exact_target_required')
    safe = mixed.sub('3.8.0-x86_64-linux', '3.9.0-x86_64-linux')
    report = check_case('safe-platform-pins', manifest, safe, surfaces, accepted: true)
    raise 'incomplete RubyZip platform inventory' unless report[:rubyzip] == %w[3.9.0 3.9.0]

    RUBYZIP_BOUNDARIES.length + affected.length + 2
  end

  def self.addressable_controls
    check_boundaries('Addressable', RubyzipFastlaneGuard::ADDRESSABLE_AFFECTED, ADDRESSABLE_BOUNDARIES)
    surfaces = ['ios/Gemfile', 'ios/Gemfile.lock']
    suffix_edge = "      public_suffix (>= 2.0.2, < 8.0)\n"
    future_manifest, future_lock = fixture(addressable: ['2.11.0'])
    future_lock = replace_once(future_lock, suffix_edge, "      public_suffix (>= 3.0, < 8.0)\n")
    platform_manifest, platform_lock = fixture(addressable: ['2.10.0', '2.10.0-x86_64-linux'])
    suffix_row = "    public_suffix (7.0.5)\n"
    linux_suffix = "    public_suffix (7.0.5-x86_64-linux)\n"
    both_suffixes = replace_once(platform_lock, suffix_row, suffix_row + linux_suffix)
    platform_versions = [['2.10.0', 'ruby'], ['2.10.0', 'x86_64-linux']]
    positive = {
      'canonical-addressable' => [fixture, [['2.10.0', 'ruby']]],
      'future-safe-release' => [[future_manifest, future_lock], [['2.11.0', 'ruby']]],
      'generic-suffix-covers-both' => [[platform_manifest, platform_lock], platform_versions],
      'generic-and-native-suffix' => [[platform_manifest, both_suffixes], platform_versions],
      'all-safe-platforms' => [fixture(addressable: ['2.10.0', '2.10.1-x86_64-linux']),
                               [['2.10.0', 'ruby'], ['2.10.1', 'x86_64-linux']]]
    }
    positive.each do |name, (inputs, expected)|
      report = check_case(name, *inputs, surfaces, accepted: true)
      actual = report.fetch(:addressable).map { |row| [row.fetch(:version), row.fetch(:platform)] }
      unless actual.sort == expected.sort && report[:addressable_advisory_records] == ADDRESSABLE_BOUNDARIES.keys
        raise "#{name}: incomplete Addressable postcondition #{actual.inspect}"
      end
    end

    manifest, lock = fixture
    edge = "      addressable (>= 2.9.0, < 3.0.0)\n"
    spec = "    addressable (2.10.0)\n#{suffix_edge}"
    platform_spec = "    addressable (2.10.0-x86_64-linux)\n"
    direct_manifest = manifest + "gem \"addressable\", \"= 2.10.0\"\n"
    direct_lock = replace_once(lock, "DEPENDENCIES\n", "DEPENDENCIES\n  addressable (= 2.10.0)\n")
    without_spec = replace_once(lock, spec, '')
    fastlane_row = "    fastlane (2.237.0)\n"
    git_spec = replace_once(without_spec, fastlane_row, spec + fastlane_row)
    linux_fastlane = replace_once(platform_lock, fastlane_row, "    fastlane (2.237.0-x86_64-linux)\n")
    linux_only_suffix = replace_once(platform_lock, suffix_row, linux_suffix)
    missing_platform_edge = replace_once(platform_lock, platform_spec + suffix_edge, platform_spec)
    affected = 'addressable_affected:GHSA-cwmp-x65r-27fv'
    edge_hold = 'fastlane_addressable_compatibility_missing'
    suffix_hold = 'addressable_public_suffix_requirement_mismatch'
    negatives = {
      'affected-base' => [fixture(addressable: ['2.9.1']), affected],
      'affected-inclusive-upper-bound' => [fixture(addressable: ['2.9.2']), affected],
      'affected-previous-base' => [fixture(addressable: ['2.9.0']), affected],
      'affected-older-release' => [fixture(addressable: ['2.7.0']), affected],
      # These releases must hit later advisories before generic Fastlane incompatibility.
      'affected-before-first-range' => [fixture(addressable: ['2.3.0']), 'addressable_affected:GHSA-qg8x-qm93-fw27'],
      'affected-at-two' => [fixture(addressable: ['2.0.0']), 'addressable_affected:GHSA-v6hg-69pc-4f3f'],
      'affected-legacy-range' => [fixture(addressable: ['1.9.9']), 'addressable_affected:GHSA-qq38-m9mg-xjj5'],
      'incompatible-release' => [fixture(addressable: ['3.0.0']), 'incompatible_lock_dependency'],
      'high-prerelease' => [fixture(addressable: ['2.11.0.pre']), 'invalid_addressable_version'],
      'invalid-version-record' => [fixture(addressable: ['nonsense']), 'Malformed version number string nonsense'],
      'noncanonical-version' => [fixture(addressable: ['2.010.0']), 'invalid_addressable_version'],
      'padded-version' => [fixture(addressable: [' 2.10.0']), 'invalid_addressable_row'],
      'empty-version' => [fixture(addressable: ['']), 'invalid_addressable_row'],
      'platform-alias' => [fixture(addressable: ['2.10.0-ruby']), 'invalid_addressable_row'],
      'invalid-edge-platform' => [[manifest, replace_once(lock, edge, "      addressable (>= 2.9.0, < 3.0.0-linux)\n")],
                                  'invalid_addressable_row'],
      'invalid-spec-marker' => [[manifest, replace_once(lock, 'addressable (2.10.0)', 'addressable (2.10.0)!')],
                                'invalid_addressable_row'],
      'missing-with-live-edge' => [fixture(addressable: []), 'addressable_missing'],
      'absent-edge-and-spec' => [[manifest, replace_once(without_spec, edge, '')], 'addressable_missing'],
      'orphan-spec' => [[manifest, replace_once(lock, edge, '')], edge_hold],
      'duplicate-fastlane-edge' => [[manifest, replace_once(lock, edge, edge * 2)], edge_hold],
      'weakened-fastlane-edge' => [[manifest, replace_once(lock, edge, "      addressable (>= 2.0.0, < 3.0.0)\n")], edge_hold],
      'missing-suffix-edge' => [[manifest, replace_once(lock, suffix_edge, '')], suffix_hold],
      'weakened-suffix-edge' => [[manifest, replace_once(lock, suffix_edge, "      public_suffix (< 8.0)\n")], suffix_hold],
      'duplicate-suffix-edge' => [[manifest, replace_once(lock, suffix_edge, suffix_edge * 2)], suffix_hold],
      'missing-platform-suffix-edge' => [[platform_manifest, missing_platform_edge], suffix_hold],
      'linux-only-fastlane' => [[platform_manifest, linux_fastlane], 'missing_fastlane_platform'],
      'linux-only-suffix' => [[platform_manifest, linux_only_suffix], 'missing_public_suffix_platform'],
      'safe-first-affected-later' => [fixture(addressable: ['2.10.0', '2.9.2-x86_64-linux']), affected],
      'uncovered-ruby-platform' => [fixture(addressable: ['2.10.0-x86_64-linux']), 'missing_addressable_platform'],
      'duplicate-identical-spec' => [fixture(addressable: ['2.10.0', '2.10.0']), 'missing_or_duplicate_lock_dependency'],
      'same-platform-ambiguity' => [fixture(addressable: ['2.10.0', '2.11.0']), 'ambiguous_addressable_platform'],
      'non-registry-spec' => [[manifest, git_spec], 'unexpected_lock_source'],
      'manifest-alias' => [[replace_once(direct_manifest, '"addressable"', '"Addressable"'), direct_lock],
                           'dependency_alias_forbidden'],
      'root-lock-alias' => [[direct_manifest, replace_once(direct_lock, '  addressable (= 2.10.0)', '  Address-able (= 2.10.0)')],
                            'dependency_alias_forbidden'],
      'spec-alias' => [[manifest, replace_once(lock, spec, spec.sub('addressable', 'address_able'))], 'dependency_alias_forbidden'],
      'edge-alias' => [[manifest, replace_once(lock, edge, edge.sub('addressable', 'address.able'))], 'dependency_alias_forbidden']
    }
    negatives.each do |name, (inputs, diagnostic)|
      check_case(name, *inputs, surfaces, expected_hold: diagnostic)
    end
    ADDRESSABLE_BOUNDARIES.length + positive.length + negatives.length
  end

  def self.run
    count = 0
    Dir.mktmpdir('rubyzip-fastlane-guard-fixtures') do |directory|
      Dir.chdir(directory) do
        lookalike = 'CFPropertyList 3x0y8'
        anchor = 'CFPropertyList (3.0.8)'
        changed = replace_once("#{lookalike}\n#{anchor}", anchor, 'changed')
        raise 'fixture substitution must be literal' unless changed == "#{lookalike}\nchanged"

        count += 1
        count += rubyzip_controls
        count += addressable_controls
        ['3.9.0', '3.9.1', '3.10.0'].each do |version|
          report = check_case(version, *fixture(version), ['ios/Gemfile', 'ios/Gemfile.lock'], accepted: true)
          unless report[:status] == 'PASS' && report[:rubyzip] == [version] &&
                 report[:fastlane_revision] == REVISION && report[:independent_advisories] == 7 &&
                 report[:advisory_records] == RUBYZIP_BOUNDARIES.keys &&
                 report[:tracked_surfaces] == ['ios/Gemfile', 'ios/Gemfile.lock']
            raise "#{version}: incomplete accepted evidence"
          end
          count += 1
        end
        ['6.0.2', '7.0.5', '7.9.0'].each do |version|
          report = check_case("public_suffix_#{version}", *fixture('3.9.0', version),
                              ['ios/Gemfile', 'ios/Gemfile.lock'], accepted: true)
          raise "#{version}: incomplete selected suffix evidence" unless report[:status] == 'PASS'

          count += 1
        end
        ['7.0.5.pre', '8.0.0', 'nonsense'].each do |version|
          check_case("public_suffix_#{version}", *fixture('3.9.0', version),
                     ['ios/Gemfile', 'ios/Gemfile.lock'])
          count += 1
        end
        check_case('hyphenated-prerelease', *fixture('3.4.0-pre'), ['ios/Gemfile', 'ios/Gemfile.lock'])
        count += 1
        %w[1.2.0 1.2.1 1.2.2 1.3.0 2.4.1 3.4.0.rc1 3.9.1.pre 4.0.0].each do |version|
          check_case(version, *fixture(version), ['ios/Gemfile', 'ios/Gemfile.lock'],
                     expected_hold: 'rubyzip_incompatible')
          count += 1
        end
        %w[
          new_surface missing_surface surface_alias duplicate_surface invalid_manifest manifest_code
          interpolation escaped_name dependency_alias duplicate_manifest duplicate_option wrong_source
          short_ref wrong_revision version_spoof duplicate_spec duplicate_dependency duplicate_edge
          duplicate_section duplicate_source_option unsupported_section malformed_lock missing_rubyzip
          missing_pin_marker manifest_lock_mismatch incompatible_fork unsafe_constraint cfpropertylist_floor
          public_suffix_constraint public_suffix_requirement_mismatch
          public_suffix_duplicate_manifest public_suffix_duplicate_spec
          public_suffix_duplicate_dependency public_suffix_source_mismatch
          jwt_floor json_floor excon_floor bundler_drift empty_platforms
          duplicate_platform trailing_source_alias
        ].each do |mutation|
          manifest, lock = fixture
          surfaces = ['ios/Gemfile', 'ios/Gemfile.lock']
          case mutation
          when 'new_surface' then surfaces << 'other/Gemfile'
          when 'missing_surface' then surfaces.pop
          when 'surface_alias' then surfaces << 'ios/gems.rb'
          when 'duplicate_surface' then surfaces << 'ios/Gemfile'
          when 'invalid_manifest' then manifest += 'gem "unfinished'
          when 'manifest_code' then manifest += "File.write(\"forbidden-side-effect\", \"must not execute\")\n"
          when 'interpolation' then manifest = manifest.gsub('"rubyzip"', '"ruby#{"zip"}"')
          when 'escaped_name' then manifest = manifest.gsub('"rubyzip"') { '"\x72ubyzip"' }
          when 'dependency_alias'
            manifest, lock = manifest.gsub('rubyzip', 'RubyZip'), lock.gsub('rubyzip', 'RubyZip')
          when 'duplicate_manifest' then manifest += "gem \"rubyzip\", \"= 3.9.0\"\n"
          when 'duplicate_option'
            manifest = manifest.gsub("git: \"#{FORK}\"", "git: \"#{FORK}\", git: \"#{FORK}\"")
          when 'wrong_source'
            manifest, lock = manifest.gsub(FORK, 'https://github.com/other/fastlane.git'), lock.gsub(FORK, 'https://github.com/other/fastlane.git')
          when 'short_ref'
            manifest, lock = manifest.gsub(REVISION, REVISION[0, 7]), lock.gsub(REVISION, REVISION[0, 7])
          when 'wrong_revision' then lock = lock.gsub("revision: #{REVISION}", "revision: #{'0' * 40}")
          when 'version_spoof'
            manifest, lock = manifest.gsub('2.237.0', '2.238.0'), lock.gsub('2.237.0', '2.238.0')
          when 'duplicate_spec'
            lock = lock.gsub('    rubyzip (3.9.0)', "    rubyzip (3.9.0)\n    rubyzip (3.9.0)")
          when 'duplicate_dependency'
            lock = lock.gsub('  rubyzip (= 3.9.0)', "  rubyzip (= 3.9.0)\n  rubyzip (= 3.9.0)")
          when 'duplicate_edge'
            lock = lock.gsub('      rubyzip (>= 3.4.0, < 4.0.0)', "      rubyzip (>= 3.4.0, < 4.0.0)\n      rubyzip (>= 3.4.0, < 4.0.0)")
          when 'duplicate_section' then lock += "\nBUNDLED WITH\n   2.4.22\n"
          when 'duplicate_source_option'
            lock = lock.gsub("  remote: #{FORK}", "  remote: #{FORK}\n  remote: #{FORK}")
          when 'unsupported_section' then lock += "\nUNTRUSTED\n  extension\n"
          when 'malformed_lock' then lock = lock.gsub('    rubyzip (3.9.0)', '    rubyzip (nonsense)')
          when 'missing_rubyzip' then lock = lock.gsub("    rubyzip (3.9.0)\n", '')
          when 'missing_pin_marker' then lock = lock.gsub('fastlane (= 2.237.0)!', 'fastlane (= 2.237.0)')
          when 'manifest_lock_mismatch' then manifest = manifest.gsub('"= 3.9.0"', '"= 3.9.1"')
          when 'incompatible_fork'
            lock = lock.gsub('rubyzip (>= 3.4.0, < 4.0.0)', 'rubyzip (>= 2.0.0, < 3.0.0)')
          when 'unsafe_constraint'
            manifest, lock = manifest.gsub('"= 3.9.0"', '">= 0"'), lock.gsub('rubyzip (= 3.9.0)', 'rubyzip (>= 0)')
          when 'cfpropertylist_floor' then lock = lock.gsub('    CFPropertyList (3.0.8)', '    CFPropertyList (4.0.0)')
          when 'public_suffix_constraint'
            manifest, lock = manifest.gsub('"< 8"', '"< 9"'), lock.gsub('public_suffix (< 8)', 'public_suffix (< 9)')
          when 'public_suffix_requirement_mismatch'
            lock = lock.gsub('public_suffix (< 8)', 'public_suffix (< 9)')
          when 'public_suffix_duplicate_manifest'
            manifest += "gem \"public_suffix\", \"< 8\"\n"
          when 'public_suffix_duplicate_spec'
            lock = lock.gsub('    public_suffix (7.0.5)', "    public_suffix (7.0.5)\n    public_suffix (7.0.5)")
          when 'public_suffix_duplicate_dependency'
            lock = lock.gsub('  public_suffix (< 8)', "  public_suffix (< 8)\n  public_suffix (< 8)")
          when 'public_suffix_source_mismatch'
            lock = lock.gsub('  remote: https://rubygems.org/', '  remote: https://mirror.invalid/')
          when 'jwt_floor' then lock = lock.gsub('jwt (3.2.0)', 'jwt (3.1.0)')
          when 'json_floor' then lock = lock.gsub('json (2.19.9)', 'json (2.19.8)')
          when 'excon_floor' then lock = lock.gsub('excon (1.12.0)', 'excon (1.11.0)')
          when 'bundler_drift' then lock = lock.gsub('   2.4.22', '   2.5.11')
          when 'empty_platforms' then lock = lock.gsub("PLATFORMS\n  ruby", 'PLATFORMS')
          when 'duplicate_platform' then lock = lock.gsub("PLATFORMS\n  ruby", "PLATFORMS\n  ruby\n  ruby")
          when 'trailing_source_alias' then lock = lock.gsub("  remote: #{FORK}", "  remote: #{FORK}/")
          else raise "Unimplemented fixture: #{mutation}"
          end
          expected_hold = case mutation
                          when 'excon_floor', 'jwt_floor', 'json_floor' then 'retained_dependency_floor_failed'
                          when 'duplicate_manifest' then 'missing_or_duplicate_manifest_dependency'
                          when 'duplicate_spec', 'duplicate_dependency' then 'missing_or_duplicate_lock_dependency'
                          when 'malformed_lock' then 'Malformed version number string nonsense'
                          when 'missing_rubyzip' then 'rubyzip_missing'
                          when 'manifest_lock_mismatch' then 'manifest_lock_requirement_mismatch'
                          when 'unsafe_constraint' then 'rubyzip_exact_target_required'
                          when 'incompatible_fork' then 'fastlane_rubyzip_compatibility_missing'
                          end
          check_case(mutation, manifest, lock, surfaces, expected_hold: expected_hold)
          count += 1
        end
      end
    end
    puts(JSON.generate(status: 'PASS', cases: count, ruby: RUBY_VERSION, bundler: Bundler::VERSION))
  end
end

RubyzipFastlaneFixtures.run
