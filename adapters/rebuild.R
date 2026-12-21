# Recompute from declared observations. Never infer a design from a p-value.
a <- commandArgs(TRUE)
jobs <- jsonlite::read_json(a[1], simplifyVector=FALSE)
one <- function(z) {
  x <- lapply(z$values, function(g) as.numeric(unlist(g)))
  if (any(lengths(x)<2) || any(!is.finite(unlist(x)))) stop("missing or insufficient observations")
  summaries <- lapply(x,function(g) list(n=length(g),mean=mean(g),median=median(g),
    sd=sd(g),sem=sd(g)/sqrt(length(g))))
  out <- list(groups=summaries,method=z$method)
  if (z$method=="summary") return(out)
  if (z$method=="anova") {
    y <- unlist(x)
    group <- factor(rep(seq_along(x),lengths(x)))
    fit <- summary(aov(y~group))[[1]]
    out$p <- fit[1,5]
    out$statistic <- fit[1,4]
    out$df <- fit[,1]
    if (!is.null(z$family)) {
      if(z$family < 1) stop("invalid family")
      out$contrasts <- lapply(combn(seq_along(x),2,simplify=FALSE), function(ij) {
        t <- abs(diff(sapply(x[ij],mean)))/sqrt(fit[2,3]*sum(1/lengths(x[ij])))
        list(groups=ij,bonferroni=min(1,z$family*2*pt(-t,fit[2,1])))
      })
    }
  } else {
    if(length(x)!=2) stop("expected two groups")
    alt <- z$alternative
    fit <- switch(z$method,
      student=t.test(x[[1]],x[[2]],alternative=alt,var.equal=TRUE),
      welch=t.test(x[[1]],x[[2]],alternative=alt),
      paired=t.test(x[[1]],x[[2]],alternative=alt,paired=TRUE),
      signed=,rank=wilcox.test(x[[1]],x[[2]],alternative=alt,paired=z$method=="signed",
        exact=z$exact,correct=z$correct),
      pearson=cor.test(x[[1]],x[[2]],alternative=alt,method="pearson"),
      stop("unsupported test"))
    out$p <- fit$p.value
    out$df <- unname(fit$parameter)
    out$statistic <- unname(fit$statistic)
    out$estimate <- unname(fit$estimate)
    out$ci <- unname(fit$conf.int)
  }
  if(!is.finite(out$p)) stop("undefined probability")
  out
}
res <- lapply(jobs,function(z)tryCatch(one(z),warning=function(e) list(error=conditionMessage(e)),
 error=function(e) list(error=conditionMessage(e))))
jsonlite::write_json(list(engine=R.version.string,results=res),a[2],auto_unbox=TRUE,digits=16,null="null")
