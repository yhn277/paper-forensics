# Descriptive suffix screen only. Decimal rounding/quantization breaks uniformity.
args <- commandArgs(trailingOnly=TRUE)
d <- read.csv(args[1], colClasses=c("integer","integer","character","character"))
out <- list()
for (g in split(d, interaction(d$column, d$digits, drop=TRUE))) {
  g <- g[!duplicated(g$value), ]
  if (nrow(g)<8) next
  counts <- table(g$suffix)
  for (sig in names(counts[counts>=8])) {
    k <- as.integer(counts[sig])
    if (k < 3*nrow(g)/90) next
    out[[length(out)+1L]] <- list(column=g$column[1],digits=g$digits[1],
      suffix=sig,distinct=k,total=nrow(g),status="DIAGNOSTIC_ONLY")
  }
}
jsonlite::write_json(list(eligible_rows=nrow(d),diagnostics=out),args[2],auto_unbox=TRUE,pretty=TRUE)
