# Allow-list and scrubbing for the ipl log pipeline (docs/logging.md, "What is stored"). Loaded by Logstash's
# ruby filter (path => ...). Only the fields named here reach Elasticsearch; everything else the collector or
# the application sends is discarded. The logic is plain Ruby on hashes and strings (module IplSanitize), so it
# is tested outside Logstash.

module IplSanitize
  # Backend JSON fields kept (docs/contracts.md section 6). "ts" becomes @timestamp.
  APP_FIELDS = %w[
    level service instance git_commit logger event message
    method route path status latency_ms request_id model_version feature_version
    prediction_type match_id teams venue win_probability n_timeline_entries
    component error_type stack_trace
  ].freeze

  # "?" and everything up to the next space or quote: query strings of URLs in any message.
  QUERY_STRING = /\?[^\s"']*/

  # Token-like values that must never be stored, even if an application printed them.
  REDACT = [
    /\bhv[sbr]\.[A-Za-z0-9_\-.]+/,                                       # Vault tokens
    /\b(?:bearer|basic)\s+[A-Za-z0-9._~+\/=\-]+/i,                       # Authorization values
    /\b(?:authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-vault-token)\s*[:=]\s*[^\s,;]+/i,
    /\b(?:password|passwd|secret|token|api_key|apikey|cursor|session_id|sessionid)\s*[:=]\s*[^\s,;&]+/i
  ].freeze

  MAX_ARRAY = 20

  module_function

  def scrub(text, max)
    s = text.to_s.gsub(QUERY_STRING, "")
    REDACT.each { |re| s = s.gsub(re, "[REDACTED]") }
    s.length > max ? s[0, max] + "...[cut]" : s
  end

  # Scalars and flat arrays only; objects and nulls are dropped.
  def clean_value(value, max)
    case value
    when String then scrub(value, max)
    when Integer, TrueClass, FalseClass then value
    when Numeric then value.to_f
    when Array
      value.select { |x| x.is_a?(String) || x.is_a?(Numeric) }.first(MAX_ARRAY)
           .map { |x| x.is_a?(String) ? scrub(x, max) : x }
    end
  end

  # Fields to store for one log line. app: the parsed JSON object (or nil); message: the raw line.
  def build(message, app, max)
    out = {}
    if app.is_a?(Hash) && app["event"].is_a?(String)
      APP_FIELDS.each do |key|
        next unless app.key?(key)
        value = clean_value(app[key], max)
        out[key] = value unless value.nil?
      end
      out["status"] = out["status"].to_i if out["status"].is_a?(Numeric)
      if out["event"] == "http_request" && out["status"].is_a?(Integer)
        out["is_error"] = out["status"] >= 500 ? 1 : 0
      end
      out["structured"] = true
    else
      out["message"] = scrub(message, max)
      out["structured"] = false
    end
    out
  end
end

def register(params)
  @max_message_chars = (params["max_message_chars"] || 2048).to_i
end

def filter(event)
  namespace = event.get("[kubernetes][namespace]")
  pod = event.get("[kubernetes][pod][name]")
  container = event.get("[kubernetes][container][name]")
  app = event.get("[@metadata][app]")
  fields = IplSanitize.build(event.get("message"), app, @max_message_chars)

  # Remove everything the collector sent (agent, host, input, log, ecs, ...); @metadata is not in to_hash.
  event.to_hash.each_key { |key| event.remove(key) unless key == "@timestamp" }

  fields.each { |key, value| event.set(key, value) }
  event.set("[kubernetes][namespace]", namespace.to_s)
  event.set("[kubernetes][pod][name]", pod.to_s)
  event.set("[kubernetes][container][name]", container.to_s)
  event.set("source", container.to_s)
  event.set("[@metadata][ts]", app["ts"]) if fields["structured"] && app["ts"].is_a?(String)
  [event]
end
