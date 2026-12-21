# Receives explicit text pages or a curated design table, never a raw PDF.
args <- commandArgs(TRUE)
mode <- args[1]
input <- args[2]
output <- args[3]
if (file.exists(output)) stop("Choose a new output path")
library(jsonlite)
missing_package <- function(p) list(status="MISSING_ASSET", package=p)
audit <- function() {
  if (mode=="statcheck") {
    if (!requireNamespace("statcheck",quietly=TRUE)) return(missing_package("statcheck"))
    pages <- fromJSON(input)
    if (!length(pages) || !any(nzchar(trimws(pages)))) return(list(status="NO_INPUT"))
    fit <- as.data.frame(statcheck::statcheck(pages, messages=FALSE))
    if (!nrow(fit)) return(list(status="NO_EXTRACTABLE_TESTS",n_extracted=0,rows=list()))
    names(fit)[names(fit)=="source"] <- "page"
    return(list(status="PARTIAL", n_extracted=nrow(fit), rows=fit,
                note="Check reported tails, rounding and multiple testing against the source."))
  }
  if (grepl("[.]xlsx$",input,ignore.case=TRUE)) {
    if (!requireNamespace("readxl",quietly=TRUE)) return(missing_package("readxl"))
    if (!nzchar(args[4])) return(list(status="SHEET_REQUIRED"))
    d <- as.data.frame(readxl::read_excel(input,sheet=args[4],col_types="text"))
  } else d <- read.csv(input,colClasses="character",check.names=FALSE,fileEncoding="UTF-8")
  fields <- if (mode=="meta") c("experiment_id","yi","vi") else
    c("experiment_id","unit_id","observation_id","condition","outcome")
  if (anyDuplicated(names(d)) || !all(fields %in% names(d)))
    return(list(status="MISSING_KEYS", required=fields))
  d <- d[fields]
  if (!nrow(d) || anyNA(d) || any(trimws(as.matrix(d))=="")) return(list(status="INCOMPLETE_INPUT"))
  if (mode=="meta") {
    if (!requireNamespace("metafor",quietly=TRUE)) return(missing_package("metafor"))
    yi <- as.numeric(d$yi)
    vi <- as.numeric(d$vi)
    if (nrow(d)<3 || anyDuplicated(d$experiment_id) || any(!is.finite(c(yi,vi))) || any(vi<=0))
      return(list(status="CHECK_DESIGN"))
    m <- metafor::rma.uni(yi=yi,vi=vi,method="REML",test="knha")
    return(list(status="PARTIAL",k=m$k,estimate=as.numeric(m$b),ci=c(m$ci.lb,m$ci.ub),tau2=m$tau2))
  }
  d$outcome <- as.numeric(d$outcome)
  if (any(!is.finite(d$outcome)) || anyDuplicated(d[c("experiment_id","unit_id","observation_id")]))
    return(list(status="CHECK_ROWS"))
  d$unit <- factor(as.integer(interaction(as.integer(factor(d$experiment_id)),as.integer(factor(d$unit_id)),drop=TRUE)))
  d$condition <- factor(d$condition)
  d$experiment_id <- factor(d$experiment_id)
  units <- aggregate(outcome~experiment_id+unit_id+condition,d,mean)
  res <- list(status="PARTIAL",n_observations=nrow(d),n_units=nlevels(d$unit),
              unit_means=units,by_experiment=aggregate(outcome~experiment_id+condition,units,mean))
  if (mode=="design") return(res)
  if (any(rowSums(table(d$unit,d$condition)>0)>1) ||
      nlevels(d$condition)<2 || any(table(units$experiment_id,units$condition)<2) ||
      any(table(d$unit)<2)) {
    res$status <- "CHECK_DESIGN"
    return(res)
  }
  if (!requireNamespace("nlme",quietly=TRUE)) return(missing_package("nlme"))
  form <- if (nlevels(d$experiment_id)>1) outcome~condition+experiment_id else outcome~condition
  m <- nlme::lme(form,random=~1|unit,data=d,method="REML",na.action=na.fail)
  res$reference <- levels(d$condition)[1]
  res$fixed <- data.frame(term=rownames(summary(m)$tTable),summary(m)$tTable,check.names=FALSE)
  ci <- nlme::intervals(m,which="fixed")$fixed
  res$ci <- data.frame(term=rownames(ci),ci)
  if (requireNamespace("emmeans",quietly=TRUE)) {
    emm <- emmeans::emmeans(m,~condition)
    res$contrasts <- as.data.frame(summary(pairs(emm,adjust="tukey"),infer=c(TRUE,TRUE)))
  } else res$contrasts <- "MISSING_ASSET: emmeans"
  if (nlevels(d$condition)==2 && nlevels(d$experiment_id)==1) {
    res$effect <- if (requireNamespace("effectsize",quietly=TRUE))
      as.data.frame(effectsize::hedges_g(outcome~condition,data=units)) else "MISSING_ASSET: effectsize"
  }
  res
}
warnings <- character()
x <- withCallingHandlers(tryCatch(audit(),error=function(e) list(status="LOAD_FAILED", message=conditionMessage(e))),
                         warning=function(w){warnings <<- c(warnings,conditionMessage(w));invokeRestart("muffleWarning")})
x$warnings <- as.list(warnings)
x$mode <- mode
x$engine <- R.version.string
x$versions <- lapply(intersect(loadedNamespaces(),c("statcheck","nlme","jsonlite","readxl","emmeans","effectsize","metafor")),
                     function(p) paste(p,as.character(packageVersion(p))))
x$findings <- list()
write_json(x,output,pretty=TRUE,auto_unbox=TRUE,digits=NA,na="null",matrix="rowmajor")
