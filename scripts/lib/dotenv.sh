# shellcheck shell=bash
# Reads single keys of a .env file without executing it.
#
# The root .env is the application's configuration (pydantic, docker compose);
# `source`-ing it would run whatever it contains and needs every value to be
# valid shell. dotenv_get only reads the line of the key asked for.
#
#   dotenv_get KEY [FILE]   prints the value of KEY in FILE (default .env);
#                           prints nothing when the file or the key is absent.
#
# Understood: `KEY=value`, `export KEY=value`, spaces around `=`, values in
# "double" or 'single' quotes (taken verbatim, `#` included), a ` # comment`
# after an unquoted value, comment lines, CRLF line endings. The last
# definition of a key wins, as with docker compose.

dotenv_get() {
  local key=$1 file=${2:-.env} line value="" rest
  [[ $key =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || return 1
  [ -r "$file" ] || return 0
  local re="^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=[[:space:]]*(.*)$"
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    [[ $line =~ $re ]] || continue
    rest=${BASH_REMATCH[2]}
    if [[ $rest =~ ^\"([^\"]*)\" ]] || [[ $rest =~ ^\'([^\']*)\' ]]; then
      value=${BASH_REMATCH[1]}
    else
      # Unquoted: a `#` after a space starts a comment; trailing spaces go.
      value=${rest%%[[:space:]]#*}
      [[ $value == \#* ]] && value=""
      value=${value%"${value##*[![:space:]]}"}
    fi
  done < "$file"
  printf '%s' "$value"
}
